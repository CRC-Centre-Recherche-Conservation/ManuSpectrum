/**
 * Vitest unit spec — xy-parser.js generated abscissa.
 *
 * A file carrying intensities only has no X column, so the parser makes one
 * from the row position. What that position means is a claim the file has to
 * back: it is the Nth row, never the detector's channel N.
 */

import { describe, it, expect } from 'vitest';

import XyParser from './xy-parser';

const intensitiesOnly = ['12', '18', '25', '19', '11'].join('\n');

describe('the generated abscissa', () => {
    const parse = () =>
        XyParser.parse(intensitiesOnly, {
            xColumnMode: 'generate',
            headerFixedLines: 0,
        });

    it('numbers the rows from one, as every other way of counting them does', () => {
        // It was zero-based while the panel's help promised "1, 2, 3 …", so a
        // reader picking out the 722nd point landed on row 723 of the file.
        expect(parse().x).toEqual([1, 2, 3, 4, 5]);
    });

    it('keeps one abscissa per row', () => {
        const parsed = parse();
        const y = parsed.y || parsed.ys[0];

        expect(parsed.x).toHaveLength(y.length);
    });
});

describe('a trailing delimiter', () => {
    const text = ['350;0.1;', '351;0.12;', '352;0.15;'].join('\n');

    it('adds no column to a data row', () => {
        const parsed = XyParser.parse(text, { headerFixedLines: 0 });

        expect(parsed.x).toEqual([350, 351, 352]);
        expect(parsed.y).toEqual([0.1, 0.12, 0.15]);
    });

    it('keeps the names of the series aligned with the trimmed header', () => {
        const parsed = XyParser.parse(
            ['nm;a;b;', '350;1;2;', '351;3;4;'].join('\n'),
        );

        expect(parsed.seriesNames).toEqual(['a', 'b']);
        expect(parsed.ys).toEqual([
            [1, 3],
            [2, 4],
        ]);
    });
});

describe('the column count', () => {
    it('is the first data row\'s once its trailing empty cells are dropped', () => {
        const parsed = XyParser.parse('100;5;6;\n101;5;6;7', {
            delimiter: ';',
            headerFixedLines: 0,
        });
        expect(parsed.ys).toHaveLength(2);
    });
});
