import { describe, it, expect } from 'vitest';

import {
    applyTransforms,
    kubelkaMunk,
    logInverseR,
    normalizeArea,
    normalizeMax,
    referenceNormalize,
    resolveRoles,
    savitzkyGolay,
    savitzkyGolayCoefficients,
    seriesColumnIndex,
    seriesRoles,
    TRANSFORM_ANNOTATION_KEYS,
    ROLE_DARK,
    ROLE_REFERENCE,
    ROLE_Y_LEFT,
    ROLE_Y_RIGHT,
    deriveAxisLabel,
    deriveXAxisLabel,
    describeChain,
    expandStoredConfig,
    appliedConfig,
    expectsMissingReference,
} from './xy-transforms';

const closeTo = (actual, expected, precision = 10) => {
    expect(actual).toBeCloseTo(expected, precision);
};

describe('seriesColumnIndex', () => {
    it('maps series straight through in generate mode', () => {
        expect(seriesColumnIndex(0, 0, true)).toBe(0);
        expect(seriesColumnIndex(2, 0, true)).toBe(2);
    });

    it('skips over the X column otherwise', () => {
        // X is column 0, so series 0 and 1 are file columns 1 and 2.
        expect(seriesColumnIndex(0, 0, false)).toBe(1);
        expect(seriesColumnIndex(1, 0, false)).toBe(2);
    });

    it('handles an X column in the middle', () => {
        // X is column 1: series 0 -> col 0, series 1 -> col 2.
        expect(seriesColumnIndex(0, 1, false)).toBe(0);
        expect(seriesColumnIndex(1, 1, false)).toBe(2);
    });
});

describe('resolveRoles', () => {
    it('defaults every series to the left axis', () => {
        expect(resolveRoles({}, 3)).toEqual([ROLE_Y_LEFT, ROLE_Y_LEFT, ROLE_Y_LEFT]);
    });

    it('reads roles through the X-column offset', () => {
        // A FORS export: wavelength / tgt_count / ref_count.
        const config = {
            xColumnIndex: 0,
            display: {
                columnAssignments: [
                    { columnIndex: 0, role: 'x' },
                    { columnIndex: 1, role: 'yLeft' },
                    { columnIndex: 2, role: 'reference' },
                ],
            },
        };
        expect(resolveRoles(config, 2)).toEqual([ROLE_Y_LEFT, ROLE_REFERENCE]);
    });
});

describe('referenceNormalize', () => {
    it('divides the target by the white reference', () => {
        const series = [
            [10, 20, 30],
            [100, 100, 100],
        ];
        const { series: out, roles } = referenceNormalize(series, [
            ROLE_Y_LEFT,
            ROLE_REFERENCE,
        ]);

        expect(out).toHaveLength(1);
        expect(out[0]).toEqual([0.1, 0.2, 0.3]);
        // The reference column is consumed, not plotted.
        expect(roles).toEqual([ROLE_Y_LEFT]);
    });

    it('subtracts the dark current first', () => {
        // R = (S - D) / (W - D) = (30 - 10) / (110 - 10) = 0.2
        const series = [[30], [110], [10]];
        const { series: out } = referenceNormalize(series, [
            ROLE_Y_LEFT,
            ROLE_REFERENCE,
            ROLE_DARK,
        ]);
        expect(out).toHaveLength(1);
        closeTo(out[0][0], 0.2);
    });

    it('leaves the data untouched when no reference is tagged', () => {
        const series = [[1, 2, 3]];
        const { series: out } = referenceNormalize(series, [ROLE_Y_LEFT]);
        expect(out).toBe(series);
    });

    it('yields NaN rather than Infinity on a zero reference', () => {
        const { series: out } = referenceNormalize(
            [[5], [0]],
            [ROLE_Y_LEFT, ROLE_REFERENCE]
        );
        expect(Number.isNaN(out[0][0])).toBe(true);
    });

    it('keeps the original when every column is a reference', () => {
        const series = [[1, 2]];
        const { series: out } = referenceNormalize(series, [ROLE_REFERENCE]);
        expect(out).toBe(series);
    });
});

describe('pointwise transforms', () => {
    it('computes apparent absorbance log10(1/R)', () => {
        const out = logInverseR([1, 0.1, 0.01]);
        closeTo(out[0], 0);
        closeTo(out[1], 1);
        closeTo(out[2], 2);
    });

    it('returns NaN for a non-positive reflectance', () => {
        const out = logInverseR([0, -0.5]);
        expect(out.every(Number.isNaN)).toBe(true);
    });

    it('computes Kubelka-Munk remission', () => {
        // R = 0.5 -> (1 - 0.5)^2 / (2 * 0.5) = 0.25
        closeTo(kubelkaMunk([0.5])[0], 0.25);
        // A perfect reflector absorbs nothing.
        closeTo(kubelkaMunk([1])[0], 0);
    });

    it('scales the strongest point to one', () => {
        expect(normalizeMax([1, 2, 4])).toEqual([0.25, 0.5, 1]);
    });

    it('leaves an all-zero series alone rather than dividing by zero', () => {
        expect(normalizeMax([0, 0])).toEqual([0, 0]);
        expect(normalizeArea([0, 0])).toEqual([0, 0]);
    });

    it('scales a spectrum longer than the call stack', () => {
        // MALDI_liant41_A1_MS211-f163.csv holds 136 806 points, and normalize-max
        // is in the mass_spec palette. Math.max(...values) threw a RangeError
        // above roughly 130 000, inside a pureComputed where nothing caught it:
        // the chart stopped updating with no data and no banner.
        const points = 150000;
        const values = new Array(points).fill(1);
        values[points - 1] = 4;

        const out = normalizeMax(values);

        expect(out[0]).toBe(0.25);
        expect(out[points - 1]).toBe(1);
    });

    it('ignores the gaps when looking for the peak', () => {
        expect(normalizeMax([1, NaN, 2])).toEqual([0.5, NaN, 1]);
    });

    it('scales the total signal to one', () => {
        const out = normalizeArea([1, 1, 2]);
        closeTo(out.reduce((a, b) => a + b, 0), 1);
    });
});

describe('savitzkyGolay', () => {
    it('reproduces the classic 5-point quadratic smoothing coefficients', () => {
        // The textbook kernel is [-3, 12, 17, 12, -3] / 35.
        const coefficients = savitzkyGolayCoefficients(5, 2, 0);
        const expected = [-3 / 35, 12 / 35, 17 / 35, 12 / 35, -3 / 35];
        coefficients.forEach((c, i) => closeTo(c, expected[i], 9));
    });

    it('leaves a polynomial of its own order untouched when smoothing', () => {
        const y = [0, 1, 4, 9, 16, 25, 36, 49, 64];
        const out = savitzkyGolay(y, { window: 5, polyOrder: 2, derivative: 0 });
        out.forEach((v, i) => closeTo(v, y[i], 6));
    });

    it('differentiates a straight line to its slope', () => {
        const y = [0, 2, 4, 6, 8, 10, 12];
        const out = savitzkyGolay(y, { window: 5, polyOrder: 2, derivative: 1 });
        out.forEach((v) => closeTo(v, 2, 6));
    });

    it('scales the derivative by the X spacing', () => {
        // Same samples, but 0.5 apart: the slope doubles.
        const y = [0, 2, 4, 6, 8, 10, 12];
        const out = savitzkyGolay(y, {
            window: 5,
            polyOrder: 2,
            derivative: 1,
            spacing: 0.5,
        });
        out.forEach((v) => closeTo(v, 4, 6));
    });

    it('finds the constant second derivative of a parabola', () => {
        const y = [0, 1, 4, 9, 16, 25, 36];
        const out = savitzkyGolay(y, { window: 5, polyOrder: 2, derivative: 2 });
        out.forEach((v) => closeTo(v, 2, 6));
    });

    it('forces the window to be odd and at least three wide', () => {
        const y = [1, 2, 3, 4, 5, 6, 7];
        expect(savitzkyGolay(y, { window: 4 })).toHaveLength(y.length);
        expect(savitzkyGolay(y, { window: 1 })).toHaveLength(y.length);
    });

    it('gives up rather than guess when the window exceeds the data', () => {
        const out = savitzkyGolay([1, 2, 3], { window: 11 });
        expect(out.every(Number.isNaN)).toBe(true);
    });
});

describe('applyTransforms', () => {
    const forsConfig = {
        xColumnIndex: 0,
        display: {
            columnAssignments: [
                { columnIndex: 0, role: 'x' },
                { columnIndex: 1, role: 'yLeft' },
                { columnIndex: 2, role: 'reference' },
            ],
        },
        transforms: [{ type: 'reference-normalize' }],
    };

    it('normalises a real FORS shape and drops the reference series', () => {
        const parsed = {
            x: [350, 351, 352],
            ys: [
                [10, 20, 30],
                [100, 100, 100],
            ],
            seriesNames: ['tgt_count', 'ref_count'],
        };

        const out = applyTransforms(parsed, forsConfig);

        expect(out.ys).toHaveLength(1);
        expect(out.ys[0]).toEqual([0.1, 0.2, 0.3]);
        expect(out.seriesNames).toEqual(['tgt_count']);
        expect(out.x).toEqual([350, 351, 352]);
    });

    it('chains normalisation into pseudo-absorbance', () => {
        const parsed = {
            x: [350],
            ys: [[10], [100]],
            seriesNames: ['tgt', 'ref'],
        };
        const out = applyTransforms(parsed, {
            ...forsConfig,
            transforms: [{ type: 'reference-normalize' }, { type: 'log-inverse-r' }],
        });
        // R = 0.1 -> log10(1 / 0.1) = 1
        closeTo(out.ys[0][0], 1);
    });

    it('handles the single-series shape', () => {
        const out = applyTransforms(
            { x: [1, 2, 3], y: [1, 2, 4] },
            { transforms: [{ type: 'normalize-max' }] }
        );
        expect(out.y).toEqual([0.25, 0.5, 1]);
        expect(out.ys).toBeUndefined();
    });

    it('returns the input untouched when there is no chain', () => {
        const parsed = { x: [1], y: [1] };
        expect(applyTransforms(parsed, {})).toBe(parsed);
        expect(applyTransforms(parsed, { transforms: [] })).toBe(parsed);
    });

    it('skips a transform it does not know rather than throwing', () => {
        const parsed = { x: [1, 2], y: [1, 2] };
        const out = applyTransforms(parsed, {
            transforms: [{ type: 'invented-in-a-later-version' }],
        });
        expect(out.y).toEqual([1, 2]);
    });

    it('accepts bare strings as well as objects', () => {
        const out = applyTransforms(
            { x: [1, 2, 3], y: [1, 2, 4] },
            { transforms: ['normalize-max'] }
        );
        expect(out.y).toEqual([0.25, 0.5, 1]);
    });

    it('does not mutate the spectrum it was given', () => {
        const parsed = { x: [1, 2, 3], y: [1, 2, 4] };
        applyTransforms(parsed, { transforms: [{ type: 'normalize-max' }] });
        expect(parsed.y).toEqual([1, 2, 4]);
    });
});

describe('deriveAxisLabel', () => {
    it('returns the base quantity when nothing is applied', () => {
        expect(deriveAxisLabel('Reflectance (%)', { transforms: [] })).toBe(
            'Reflectance (%)'
        );
        expect(deriveAxisLabel('Counts', {})).toBe('Counts');
    });

    it('keeps the measured quantity and appends how it is shown', () => {
        // Never "log10(1/R)" alone: the reader must keep the reference point.
        expect(
            deriveAxisLabel('Reflectance (%)', {
                transforms: [{ type: 'log-inverse-r' }],
            })
        ).toBe('Reflectance (%) [log10(1/R)]');
    });

    it('translates the annotations it is given', () => {
        // The caption already routed these through arches.translations; the axis
        // concatenated English, so /fr/ read "Réflectance (0-1) [smoothed]"
        // above a French caption.
        expect(
            deriveAxisLabel(
                'Réflectance (0-1)',
                { transforms: [{ type: 'smooth' }] },
                { smooth: 'lissé' }
            )
        ).toBe('Réflectance (0-1) [lissé]');
    });

    it('falls back to English rather than printing a machine key', () => {
        // A locale that has not translated a step must not put "normalize-max"
        // on the chart.
        expect(
            deriveAxisLabel(
                'Intensity (a.u.)',
                { transforms: [{ type: 'normalize-max' }] },
                { smooth: 'lissé' }
            )
        ).toBe('Intensity (a.u.) [normalised to max]');
    });

    it('leaves a formula and a proper noun alone', () => {
        // log10(1/R) and Kubelka-Munk carry no translation key by design.
        expect(TRANSFORM_ANNOTATION_KEYS['log-inverse-r']).toBeUndefined();
        expect(TRANSFORM_ANNOTATION_KEYS['kubelka-munk']).toBeUndefined();
    });

    it('does not annotate a corrective step', () => {
        // reference-normalize is what makes the label true; it does not qualify it.
        expect(
            deriveAxisLabel('Reflectance (%)', {
                transforms: [{ type: 'reference-normalize' }],
            })
        ).toBe('Reflectance (%)');
    });

    it('lists several applied steps in order', () => {
        expect(
            deriveAxisLabel('Intensity (a.u.)', {
                transforms: [
                    { type: 'smooth', window: 9 },
                    { type: 'derivative', order: 1 },
                ],
            })
        ).toBe('Intensity (a.u.) [smoothed, derivative 1]');
    });

    it('tolerates an empty base and unknown steps', () => {
        expect(deriveAxisLabel('', { transforms: [{ type: 'nope' }] })).toBe('');
        expect(deriveAxisLabel('Counts', { transforms: [{ type: 'nope' }] })).toBe(
            'Counts'
        );
    });
});

describe('describeChain', () => {
    it('returns null when nothing ran, so the caller can say "none"', () => {
        expect(describeChain({ transforms: [] })).toBeNull();
        expect(describeChain({})).toBeNull();
        expect(describeChain(null)).toBeNull();
    });

    it('names the applied steps in order', () => {
        expect(
            describeChain({
                transforms: [
                    { type: 'reference-normalize' },
                    { type: 'log-inverse-r' },
                ],
            })
        ).toBe('reference-normalize -> log-inverse-r');
    });

    it('ignores steps the engine does not know', () => {
        expect(
            describeChain({ transforms: [{ type: 'nope' }, 'reference-normalize'] })
        ).toBe('reference-normalize');
    });
});

describe('describeChain declares a spectral crop', () => {
});

describe('deriveXAxisLabel', () => {
    it('keeps the stored label when the file carries its own abscissa', () => {
        expect(
            deriveXAxisLabel('Energy (keV)', { xColumnMode: 'data' }, 'Point')
        ).toBe('Energy (keV)');
    });

    it('replaces it when the axis is the row position', () => {
        // A preset naming keV over a file that holds only intensities asserts
        // a quantity nothing in the file supplies.
        expect(
            deriveXAxisLabel('Energy (keV)', { xColumnMode: 'generate' }, 'Point')
        ).toBe('Point');
    });

    it('treats a missing mode as data, which is the common case', () => {
        expect(deriveXAxisLabel('m/z', {}, 'Point')).toBe('m/z');
        expect(deriveXAxisLabel('m/z', undefined, 'Point')).toBe('m/z');
    });
});

describe('describeChain wording', () => {
    const labels = {
        'reference-normalize': 'Divided by the white reference',
        'log-inverse-r': 'Pseudo-absorbance log10(1/R)',
    };

    it('states the steps in words a reader understands', () => {
        expect(
            describeChain(
                {
                    transforms: [
                        { type: 'reference-normalize' },
                        { type: 'log-inverse-r' },
                    ],
                },
                labels
            )
        ).toBe('Divided by the white reference -> Pseudo-absorbance log10(1/R)');
    });

    it('falls back to the key rather than dropping a step it cannot name', () => {
        // A silent omission would understate what was applied, which is worse
        // than an ugly caption.
        expect(
            describeChain({ transforms: [{ type: 'smooth' }] }, labels)
        ).toBe('smooth');
    });

    it('still returns null when nothing ran', () => {
        expect(describeChain({ transforms: [] }, labels)).toBe(null);
    });
});

describe('seriesRoles', () => {
    // wavelength / white reference / target / auxiliary, in that column order —
    // the layout that made the old remap visibly wrong.
    const config = {
        xColumnIndex: 0,
        display: {
            columnAssignments: [
                { columnIndex: 0, role: 'x' },
                { columnIndex: 1, role: 'reference' },
                { columnIndex: 2, role: 'yLeft' },
                { columnIndex: 3, role: 'yRight' },
            ],
        },
        transforms: [{ type: 'reference-normalize' }],
    };

    const parsed = () => ({
        x: [350, 351, 352],
        ys: [
            [100, 100, 100],
            [10, 20, 30],
            [1, 2, 3],
        ],
        seriesNames: ['ref_count', 'tgt_count', 'aux'],
    });

    it('names the survivors of the chain, not the columns of the file', () => {
        // Both viewers used to recompute the column index from the series index
        // (`i < xColIdx ? i : i + 1`), a formula that only holds before a
        // transform removes anything. Here the reference is dropped, so the
        // survivor at index 0 was read as the reference column and the yRight
        // series was plotted on the left axis in the wrong unit.
        const out = applyTransforms(parsed(), config);

        expect(out.ys).toHaveLength(2);
        expect(seriesRoles(out, config)).toEqual([ROLE_Y_LEFT, ROLE_Y_RIGHT]);
    });

    it('keeps names and roles aligned after the removal', () => {
        const out = applyTransforms(parsed(), config);

        expect(out.seriesNames).toEqual(['tgt_count', 'aux']);
    });

    it('falls back to the file assignment when no chain ran', () => {
        const untouched = parsed();

        expect(seriesRoles(untouched, config)).toEqual([
            ROLE_REFERENCE,
            ROLE_Y_LEFT,
            ROLE_Y_RIGHT,
        ]);
    });

    it('survives a second pass whose config carries no assignments', () => {
        // The reader's lens runs on the output of the configuration chain, and
        // its own config is a bare `{ transforms }`. Re-resolving there would
        // hand every survivor the default role.
        const configured = applyTransforms(parsed(), config);
        const viewed = applyTransforms(configured, {
            transforms: [{ type: 'normalize-max' }],
        });

        expect(seriesRoles(viewed, {})).toEqual([ROLE_Y_LEFT, ROLE_Y_RIGHT]);
    });

    it('tolerates a series list it was never given', () => {
        expect(seriesRoles(undefined, config)).toEqual([]);
        expect(seriesRoles({ x: [1], y: [2] }, config)).toEqual([]);
    });
});

describe('the caption names what the reader is looking at', () => {
    const labels = {
        mean: 'Averaged into a single series',
        derivative: 'Derivative',
        smooth: 'Smoothed',
    };

    it('says the mean ran, which no column of the file survives', () => {
        // expandStoredConfig used to hand the mean to the parser and an empty
        // chain to the caption, so a curve that is no column of the file was
        // captioned as untouched.
        const expanded = expandStoredConfig({ multiYHandling: 'mean' });

        expect(expanded.transformation).toBe('mean');
        expect(describeChain(expanded, labels)).toBe(
            'Averaged into a single series'
        );
    });

    it('still hands the parser the mean it has to apply', () => {
        expect(expandStoredConfig({ multiYHandling: 'mean' }).transformation).toBe(
            'mean'
        );
        expect(
            expandStoredConfig({ multiYHandling: 'reference-normalize' })
                .transformation
        ).toBeUndefined();
    });

    it('tells a first derivative from a second', () => {
        // Both are TRANSFORM_DERIVATIVE, so a label keyed on the type alone
        // rendered them byte for byte identically — and 1st against 2nd is the
        // whole distinction in the FORS dye protocol.
        const first = { transforms: [{ type: 'derivative', order: 1, window: 9 }] };
        const second = { transforms: [{ type: 'derivative', order: 2, window: 9 }] };

        expect(describeChain(first, labels)).not.toBe(describeChain(second, labels));
        expect(describeChain(first, labels)).toBe('Derivative 1');
        expect(describeChain(second, labels)).toBe('Derivative 2');
    });

    it('states the Savitzky-Golay window when given the word for it', () => {
        expect(
            describeChain(
                { transforms: [{ type: 'derivative', order: 2, window: 9 }] },
                labels,
                'window'
            )
        ).toBe('Derivative 2 (window 9)');
    });

    it('keeps the axis terse — the order, never the window', () => {
        expect(
            deriveAxisLabel(
                'Reflectance (0-1)',
                { transforms: [{ type: 'derivative', order: 2, window: 9 }] },
                { derivative: 'dérivée' }
            )
        ).toBe('Reflectance (0-1) [dérivée 2]');
    });

    it('leaves every other step unqualified', () => {
        expect(describeChain({ transforms: [{ type: 'smooth' }] }, labels)).toBe(
            'Smoothed'
        );
    });

    it('does not annotate the axis for a mean', () => {
        // Averaging several columns of one quantity still yields that quantity.
        expect(
            deriveAxisLabel('Intensity (a.u.)', expandStoredConfig({ multiYHandling: 'mean' }))
        ).toBe('Intensity (a.u.)');
    });
});

describe('the chain that ran for a parsed file', () => {
    const fors = {
        multiYHandling: 'reference-normalize',
        display: {
            columnAssignments: [
                { columnIndex: 1, role: 'yLeft' },
                { columnIndex: 2, role: 'reference' },
            ],
        },
    };
    const expanded = expandStoredConfig(fors);

    it('keeps the reference normalisation when a parsed series holds the reference', () => {
        expect(appliedConfig(expanded, 2).transforms).toEqual([
            { type: 'reference-normalize' },
        ]);
        expect(expectsMissingReference(expanded, 2)).toBe(false);
    });

    it('drops it when the file has no reference column', () => {
        expect(appliedConfig(expanded, 1).transforms).toEqual([]);
        expect(expectsMissingReference(expanded, 1)).toBe(true);
    });

    it('expects no reference from a configuration that assigns none, yet still drops the step', () => {
        const unassigned = expandStoredConfig({
            multiYHandling: 'reference-normalize',
        });
        expect(expectsMissingReference(unassigned, 2)).toBe(false);
        expect(appliedConfig(unassigned, 2).transforms).toEqual([]);
    });

    it('leaves a separate configuration alone', () => {
        const separate = expandStoredConfig({ multiYHandling: 'separate' });
        expect(appliedConfig(separate, 1)).toBe(separate);
        expect(expectsMissingReference(separate, 1)).toBe(false);
    });

    it('reads none applied for the two-column file', () => {
        expect(describeChain(appliedConfig(expanded, 1))).toBeNull();
        expect(describeChain(appliedConfig(expanded, 2))).toBe(
            'reference-normalize'
        );
    });

    it('keeps the other steps of the chain', () => {
        const chained = {
            ...expanded,
            transforms: [{ type: 'reference-normalize' }, { type: 'log-inverse-r' }],
        };
        expect(appliedConfig(chained, 1).transforms).toEqual([
            { type: 'log-inverse-r' },
        ]);
    });
});
