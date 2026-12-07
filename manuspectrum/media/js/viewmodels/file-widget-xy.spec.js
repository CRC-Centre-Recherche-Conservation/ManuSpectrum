/**
 * Vitest unit spec — file-widget-xy.js shared chart registry.
 *
 * One node's files share a single Plotly chart, so one configuration governs
 * its axes and its view control. When the files disagree, that configuration
 * describes only some of them — and the view control would then offer a lens
 * chosen for one instrument family over another's data.
 *
 * Note: this file lives under media/js/viewmodels/, which coverage.include does
 * not target, so it executes without touching the coverage gate.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ko from 'knockout';
import $ from 'jquery';

const FORS_ID = 'c0000000-0000-4000-8000-000000000001';
const XRF_ID = 'c0000000-0000-4000-8000-000000000002';
const FORS_RN_ID = 'c0000000-0000-4000-8000-0000000000f1';
const FORS_REFL_ID = 'c0000000-0000-4000-8000-0000000000f2';
const TITLED_A_ID = 'c0000000-0000-4000-8000-0000000000a1';
const TITLED_B_ID = 'c0000000-0000-4000-8000-0000000000a2';
const TITLED_A2_ID = 'c0000000-0000-4000-8000-0000000000a3';
const NODE_ID = 'c0000000-0000-4000-8000-000000000003';

vi.mock('arches', () => ({
    default: {
        translations: {
            data: 'Data',
            xAxis: 'X Axis',
            yAxis: 'Y Axis',
            xyMixedConfigurations: 'These files use different configurations.',
            xyProcessingNone: 'none applied',
        },
    },
}));

vi.mock('viewmodels/file-widget', () => ({
    default: function FileWidgetViewModel() {
        // What the widget actually uses from its base: a file list, a place to
        // register computeds for disposal, and the URL resolver it downloads
        // through.
        this.uploadedFiles = ko.observableArray([]);
        this.disposables = [];
        this.getFileUrl = (url) => url;
    },
}));

vi.mock('utils/dispose', () => ({ default: vi.fn() }));

vi.mock('jquery', () => ({
    default: Object.assign(
        () => ({ on: vi.fn(), off: vi.fn() }),
        { ajax: vi.fn(async () => '350,10\n351,20\n352,30'), off: vi.fn() }
    ),
}));

vi.mock('utils/renderer-cache', () => ({
    parseOverrides: () => ({}),
    getRendererConfig: vi.fn(async () => ({
        configs: [
            {
                configid: FORS_ID,
                config: {
                    presetKey: 'fors',
                    display: { yAxisLabel: 'Reflectance (0-1)' },
                },
            },
            {
                configid: FORS_RN_ID,
                config: {
                    presetKey: 'fors',
                    multiYHandling: 'reference-normalize',
                    display: {
                        yAxisLabel: 'Reflectance (0-1)',
                        columnAssignments: [
                            { columnIndex: 1, role: 'yLeft' },
                            { columnIndex: 2, role: 'reference' },
                        ],
                    },
                },
            },
            {
                configid: FORS_REFL_ID,
                config: {
                    presetKey: 'fors_reflectance',
                    display: { yAxisLabel: 'Reflectance (0-1)' },
                },
            },
            ...[
                [TITLED_A_ID, 'Title A'],
                [TITLED_B_ID, 'Title B'],
                [TITLED_A2_ID, 'Title A'],
            ].map(([configid, chartTitle]) => ({
                configid,
                config: {
                    presetKey: 'fors',
                    display: { chartTitle, yAxisLabel: 'Reflectance (0-1)' },
                },
            })),
            {
                configid: XRF_ID,
                config: {
                    presetKey: 'xrf',
                    display: { yAxisLabel: 'Counts' },
                },
            },
        ],
    })),
}));

let FileWidgetXY;
beforeAll(async () => {
    FileWidgetXY = (await import('./file-widget-xy.js')).default;
});

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

const entryFor = (configId, widget, fileName = 'spectrum.csv') => ({
    _widget: widget,
    file: { rendererConfig: configId, parsingOverrides: undefined, url: '/f.csv' },
    fileName,
    parsed: ko.observable(null),
    colorIndex: 0,
    selected: ko.observable(true),
    loading: ko.observable(true),
    error: ko.observable(null),
});

describe('a chart whose files disagree', () => {
    let vm;

    beforeEach(() => {
        vm = new FileWidgetXY({ node: { nodeid: NODE_ID + Math.random() } });
    });

    it('takes its axes from the one configuration when they agree', async () => {
        await vm._loadEntryData([entryFor(FORS_ID, vm), entryFor(FORS_ID, vm)]);
        await flush();

        expect(vm.mixedConfigurations()).toBe(false);
        expect(vm.storedConfig()).not.toBeNull();
        expect(vm.chartYAxisLabel()).toBe('Reflectance (0-1)');
    });

    it('keeps its axes and views when two configurations read alike', async () => {
        await vm._loadEntryData([
            entryFor(FORS_RN_ID, vm),
            entryFor(FORS_REFL_ID, vm),
        ]);
        await flush();

        expect(vm.mixedConfigurations()).toBe(false);
        expect(vm.storedConfig()).not.toBeNull();
        expect(vm.chartYAxisLabel()).toBe('Reflectance (0-1)');
        expect(vm.showViewControl()).toBe(true);
    });

    it('empties the chart title when a file reading alike titles it differently', async () => {
        await vm._loadEntryData([entryFor(TITLED_A_ID, vm)]);
        await flush();
        expect(vm.chartTitle()).toBe('Title A');
        await vm._loadEntryData([entryFor(TITLED_B_ID, vm)]);
        await flush();

        expect(vm.mixedConfigurations()).toBe(false);
        expect(vm.chartTitle()).toBe('');
    });

    it('keeps the chart title when a file reading alike titles it the same', async () => {
        await vm._loadEntryData([entryFor(TITLED_A_ID, vm)]);
        await flush();
        await vm._loadEntryData([entryFor(TITLED_A2_ID, vm)]);
        await flush();

        expect(vm.chartTitle()).toBe('Title A');
    });

    it('stops claiming a configuration once a second one disagrees', async () => {
        await vm._loadEntryData([entryFor(FORS_ID, vm), entryFor(XRF_ID, vm)]);
        await flush();

        expect(vm.mixedConfigurations()).toBe(true);
        // Null storedConfig is what withdraws the view control: viewsFor(null)
        // offers the base quantity alone, so Kubelka-Munk cannot be applied to
        // the XRF counts sitting on the same chart.
        expect(vm.storedConfig()).toBeNull();
        expect(vm.showViewControl()).toBe(false);
    });

    it('says so rather than restating what the first configuration applied', async () => {
        await vm._loadEntryData([entryFor(FORS_ID, vm), entryFor(XRF_ID, vm)]);
        await flush();

        expect(vm.processingNote()).toBe(
            'These files use different configurations.'
        );
    });

    it('drops the Y axis label no single file answers for', async () => {
        await vm._loadEntryData([entryFor(FORS_ID, vm), entryFor(XRF_ID, vm)]);
        await flush();

        expect(vm.chartYAxisLabel()).toBe('Y Axis');
    });
});

describe('the Lin / Log buttons of the report templates', () => {
    const read = (path) =>
        readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../../templates', path), 'utf8');

    it.each([
        'views/components/cards/file-renderers/afs-reader.htm',
        'views/components/widgets/file-xy.htm',
    ])('state aria-pressed as a string on both buttons in %s', (path) => {
        const html = read(path);
        // Knockout's attr binding removes the attribute for a boolean false.
        expect(html).toContain("'aria-pressed': yLog() ? 'false' : 'true'");
        expect(html).toContain("'aria-pressed': yLog() ? 'true' : 'false'");
        expect(html).not.toMatch(/'aria-pressed': !?yLog\(\)\s*[,}]/);
    });
});

describe('the caption of a file the reference normalisation cannot run on', () => {
    it('reads none applied and warns for a two-column file', async () => {
        const vm = new FileWidgetXY({ node: { nodeid: NODE_ID + Math.random() } });
        const entry = entryFor(FORS_RN_ID, vm);
        vm.xyFileEntries.push(entry);
        await vm._loadEntryData([entry]);
        await flush();

        expect(vm.processingNote()).toBeNull();
        expect(vm.referenceMissing()).toBe(true);
    });
});

describe('the reference warning of a chart fed by several tiles', () => {
    const TWO = '350,10\n351,20\n352,30';
    const THREE = '350,10,100\n351,20,100\n352,30,100';

    const tile = async (nodeId, text, name) => {
        const vm = new FileWidgetXY({ node: { nodeid: nodeId } });
        const entry = entryFor(FORS_RN_ID, vm, name);
        vm.xyFileEntries.push(entry);
        $.ajax.mockImplementationOnce(async () => text);
        await vm._loadEntryData([entry]);
        await flush();
        return vm;
    };

    it.each([
        [
            'a two-column tile then a three-column one',
            [TWO, THREE],
            'a.csv: none applied; b.csv: reference-normalize',
        ],
        [
            'a three-column tile then a two-column one',
            [THREE, TWO],
            'a.csv: reference-normalize; b.csv: none applied',
        ],
    ])('keeps warning and names each file after %s', async (_name, texts, note) => {
        const nodeId = NODE_ID + Math.random();
        const first = await tile(nodeId, texts[0], 'a.csv');
        const second = await tile(nodeId, texts[1], 'b.csv');

        expect(second.referenceMissing()).toBe(true);
        expect(first.processingNote()).toBe(note);
    });

    it('clears the warning when the mismatching tile is removed', async () => {
        const nodeId = NODE_ID + Math.random();
        const kept = await tile(nodeId, THREE);
        const dropped = await tile(nodeId, TWO);
        expect(kept.referenceMissing()).toBe(true);

        dropped.dispose();

        expect(kept.referenceMissing()).toBe(false);
        expect(kept.processingNote()).not.toBeNull();
    });

    it('restates the caption again when the only holder of the reference is removed', async () => {
        const nodeId = NODE_ID + Math.random();
        const holder = await tile(nodeId, THREE);
        const lacking = await tile(nodeId, TWO);

        holder.dispose();

        expect(lacking.referenceMissing()).toBe(true);
        expect(lacking.processingNote()).toBeNull();
    });

    it('names each file when they ran different chains', async () => {
        const nodeId = NODE_ID + Math.random();
        const mk = async (configId, name, text) => {
            const vm = new FileWidgetXY({ node: { nodeid: nodeId } });
            const entry = entryFor(configId, vm, name);
            vm.xyFileEntries.push(entry);
            $.ajax.mockImplementationOnce(async () => text);
            await vm._loadEntryData([entry]);
            await flush();
            return vm;
        };
        const first = await mk(FORS_RN_ID, 'a.csv', THREE);
        await mk(FORS_REFL_ID, 'b.csv', TWO);

        expect(first.processingNote()).toBe(
            'a.csv: reference-normalize; b.csv: none applied'
        );
    });

    it('parenthesises a per-file caption before the view', async () => {
        const nodeId = NODE_ID + Math.random();
        const mk = async (configId, name, text) => {
            const vm = new FileWidgetXY({ node: { nodeid: nodeId } });
            const entry = entryFor(configId, vm, name);
            vm.xyFileEntries.push(entry);
            $.ajax.mockImplementationOnce(async () => text);
            await vm._loadEntryData([entry]);
            await flush();
            return vm;
        };
        const first = await mk(FORS_RN_ID, 'a.csv', THREE);
        await mk(FORS_REFL_ID, 'b.csv', TWO);
        first.selectedView('log-inverse-r');

        expect(first.processingNote()).toMatch(
            /^\(a\.csv: reference-normalize; b\.csv: none applied\) -> .+/
        );
    });

    it('states one caption without file names when both ran the same chain', async () => {
        const nodeId = NODE_ID + Math.random();
        const first = await tile(nodeId, THREE);
        await tile(nodeId, THREE);

        expect(first.processingNote()).toBe('reference-normalize');
    });

    it('leaves a single caption unparenthesised before the view', async () => {
        const nodeId = NODE_ID + Math.random();
        const first = await tile(nodeId, THREE);
        await tile(nodeId, THREE);
        first.selectedView('log-inverse-r');

        expect(first.processingNote()).toMatch(/^reference-normalize -> .+/);
    });
});
