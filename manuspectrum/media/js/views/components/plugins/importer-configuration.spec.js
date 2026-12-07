/**
 * Vitest unit spec — importer-configuration.js loading and saving.
 *
 * `referenceColumnDeclared` guards the reference-normalise choice: untagging the
 * reference column downgrades it to "separate", because the normalisation has
 * nothing to divide by. The guard must fire on a curator's edit and stay out of
 * the way while a stored configuration is being loaded into the panel.
 *
 * The save path has its own rule: a refusal must reach the curator, and must not
 * close the panel over the edit that was refused.
 *
 * Deleting refreshes the list when the configuration is gone, including when
 * someone else deleted it first, and names the reason of any other refusal.
 *
 * Note: this file lives under media/js/views/components/, which coverage.include
 * does not target, so it executes without touching the coverage gate.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import ko from 'knockout';
import { getRendererConfig, invalidate } from 'utils/renderer-cache';

vi.mock('arches', () => ({
    default: {
        translations: {
            configurationProtected: 'Protected configuration',
            configurationNotSaved: 'Configuration not saved',
            configurationNotSavedWarning: 'The server refused the change.',
            importerInUse: 'Importer in Use',
            importerInUseWarning: 'Files still use this configuration.',
        },
        urls: { renderer_config: '/renderer/config' },
    },
}));

// The vitest config stubs viewmodels/ to `{}`, which is not constructible.
vi.mock('viewmodels/alert', () => ({
    default: function AlertViewModel(type, title, text) {
        this.title = title;
        this.text = text;
    },
}));

// Bootstrap 3 reads a global jQuery at import time, which jsdom has not set up.
vi.mock('bootstrap', () => ({}));

vi.mock('utils/renderer-cache', async (importOriginal) => {
    const actual = await importOriginal();
    return {
        ...actual,
        invalidate: vi.fn(),
        getRendererConfig: vi.fn(async () => ({ configs: [] })),
    };
});

// ko.components.register() returns nothing, so grab the viewmodel constructor
// on the way past.
let ImporterConfigurationViewModel;
beforeAll(async () => {
    const realRegister = ko.components.register;
    ko.components.register = (name, config) => {
        ImporterConfigurationViewModel = config.viewModel;
    };
    await import('./importer-configuration.js');
    ko.components.register = realRegister;
});

const configWithReference = {
    configid: 'b0000000-0000-4000-8000-000000000001',
    name: "A lab's own FORS",
    description: 'target and white reference in separate columns',
    config: {
        multiYHandling: 'reference-normalize',
        display: {
            columnAssignments: [
                { columnIndex: 0, role: 'x' },
                { columnIndex: 1, role: 'yLeft' },
                { columnIndex: 2, role: 'reference' },
            ],
        },
    },
};

// The shape every seeded preset had before the column roles were added to the
// table: a normalisation declared with no column carrying the reference role.
const configWithoutAssignments = {
    configid: 'b0000000-0000-4000-8000-000000000002',
    name: 'FORS',
    description: 'wavelength / reflectance',
    config: {
        multiYHandling: 'reference-normalize',
        display: {},
    },
};

describe('loadConfiguration', () => {
    let vm;

    beforeEach(() => {
        vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
        });
    });

    it('keeps the reference-normalise choice a configuration stored', () => {
        vm.loadConfiguration(configWithReference);

        expect(vm.multiYHandling()).toBe('reference-normalize');
        expect(vm.referenceColumnDeclared()).toBe(true);
    });

    it('shows what the next configuration stored, not what the last one left', () => {
        vm.loadConfiguration(configWithReference);
        vm.loadConfiguration(configWithoutAssignments);

        // Clearing the column list flips referenceColumnDeclared true -> false
        // and wakes the guard. Loading the stored choice afterwards is what
        // keeps the panel showing the configuration rather than the guard's
        // reaction to the previous one — a single Save would otherwise write
        // that downgrade to the shared baseline.
        expect(vm.multiYHandling()).toBe('reference-normalize');
    });

    it('still downgrades when a curator untags the reference column', () => {
        vm.loadConfiguration(configWithReference);

        vm.columnAssignments()[2].role('yLeft');

        expect(vm.referenceColumnDeclared()).toBe(false);
        expect(vm.multiYHandling()).toBe('separate');
    });
});

const respondWith = (status, body) => {
    window.fetch = vi.fn(async () => ({
        ok: status >= 200 && status < 300,
        status,
        json: async () => {
            if (body === undefined) throw new Error('no body');
            return body;
        },
    }));
};

describe('saveConfigEdit', () => {
    let vm;
    let alerts;

    const buildVm = () => {
        alerts = [];
        return new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            alert: (viewModel) => alerts.push(viewModel),
        });
    };

    beforeEach(() => {
        vm = buildVm();
        vm.configurationName('A configuration');
        vm.showConfigurationPanel(true);
        vm.showImporterList(false);
    });

    it('closes the panel once the server has accepted the change', async () => {
        respondWith(200, { configid: 'x' });

        await vm.saveConfigEdit();

        expect(vm.showConfigurationPanel()).toBe(false);
        expect(vm.showImporterList()).toBe(true);
        expect(alerts).toHaveLength(0);
    });

    it('keeps the panel open and names the reason on a protected refusal', async () => {
        // A seeded preset edited by a non-superuser. The panel used to close on
        // this exactly as it does on success, so a curator saw their edit vanish
        // and had no way to tell it had been rejected.
        respondWith(403, {
            saved: false,
            reason: 'protected',
            message: 'This configuration is part of the shared baseline.',
        });

        await vm.saveConfigEdit();

        expect(vm.showConfigurationPanel()).toBe(true);
        expect(alerts).toHaveLength(1);
        expect(alerts[0].title).toBe('Protected configuration');
        expect(alerts[0].text).toBe(
            'This configuration is part of the shared baseline.'
        );
    });

    it('refreshes the list when the configuration no longer exists', async () => {
        respondWith(404, {
            saved: false,
            reason: 'not_found',
            message: 'This configuration no longer exists.',
        });
        invalidate.mockClear();
        getRendererConfig.mockClear();

        await vm.saveConfigEdit();

        expect(vm.showConfigurationPanel()).toBe(true);
        expect(alerts).toHaveLength(1);
        expect(alerts[0].text).toBe('This configuration no longer exists.');
        expect(invalidate).toHaveBeenCalledTimes(1);
        expect(getRendererConfig).toHaveBeenCalledTimes(1);
    });

    it('hands the alert the server message as escaped text, never markup', async () => {
        respondWith(409, {
            saved: false,
            reason: 'not_found',
            message: '<img src=x onerror="alert(1)">',
        });

        await vm.saveConfigEdit();

        expect(alerts[0].text).not.toContain('<img');
        expect(alerts[0].text).toContain('&lt;img');
    });

    it('still reports a failure that carries no body', async () => {
        // A 500 from RendererConfig.DoesNotExist has no JSON to read.
        respondWith(500, undefined);

        await vm.saveConfigEdit();

        expect(vm.showConfigurationPanel()).toBe(true);
        expect(alerts).toHaveLength(1);
        expect(alerts[0].title).toBe('Configuration not saved');
        expect(alerts[0].text).toBe('The server refused the change.');
    });
});

describe('startNewConfiguration', () => {
    let vm;

    beforeEach(() => {
        vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
        });
    });

    it('carries nothing over from the configuration last edited', () => {
        vm.loadConfiguration({
            ...configWithReference,
            config: {
                ...configWithReference.config,
                delimiterCharacter: '|',
                display: {
                    ...configWithReference.config.display,
                    chartTitle: 'A lab chart',
                    xAxisLabel: 'Wavelength (nm)',
                },
            },
        });

        vm.startNewConfiguration();

        expect(vm.editConfigurationId()).toBeUndefined();
        expect(vm.configurationName()).toBeUndefined();
        expect(vm.chartTitle()).toBeUndefined();
        expect(vm.xAxisLabel()).toBeUndefined();
        expect(vm.dataDelimiter()).toBeUndefined();
        expect(vm.columnAssignments()).toHaveLength(0);
        expect(vm.multiYHandling()).toBe('separate');
    });

    it('opens the panel on the list it replaces', () => {
        vm.startNewConfiguration();

        expect(vm.showConfigurationPanel()).toBe(true);
        expect(vm.showImporterList()).toBe(false);
    });

    it('releases a delimiter that had disabled saving', () => {
        // The case that made a configuration uneditable for good: a stored
        // delimiter that is not a valid expression raises invalidDelimiter,
        // which disables Save — and the field that could repair it was gone.
        vm.loadConfiguration({
            ...configWithReference,
            config: { ...configWithReference.config, delimiterCharacter: '[a' },
        });
        expect(vm.invalidDelimiter()).toBe(true);

        vm.startNewConfiguration();

        expect(vm.invalidDelimiter()).toBe(false);
    });
});

describe('performDelete', () => {
    const stored = { configid: 'b0000000-0000-4000-8000-000000000003' };
    let vm;
    let alerts;

    beforeEach(() => {
        alerts = [];
        vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            alert: (viewModel) => alerts.push(viewModel),
        });
        invalidate.mockClear();
        getRendererConfig.mockClear();
    });

    it('refreshes the list once the configuration is deleted', async () => {
        respondWith(200, { deleted: true, config: { ...stored, name: 'Mine' } });

        await vm.performDelete(stored);

        expect(alerts).toHaveLength(0);
        expect(invalidate).toHaveBeenCalledTimes(1);
        expect(getRendererConfig).toHaveBeenCalledTimes(1);
    });

    it('says the configuration is in use when files still point at it', async () => {
        respondWith(200, { deleted: false, reason: 'in_use' });

        await vm.performDelete(stored);

        expect(alerts).toHaveLength(1);
        expect(alerts[0].title).toBe('Importer in Use');
        expect(alerts[0].text).toBe('Files still use this configuration.');
        expect(invalidate).not.toHaveBeenCalled();
    });

    it('treats a configuration already gone as deleted', async () => {
        respondWith(404, {
            deleted: false,
            reason: 'not_found',
            message: 'This configuration no longer exists.',
        });

        await vm.performDelete(stored);

        expect(alerts).toHaveLength(0);
        expect(invalidate).toHaveBeenCalledTimes(1);
        expect(getRendererConfig).toHaveBeenCalledTimes(1);
    });

    it('names the reason on a protected refusal', async () => {
        respondWith(403, {
            deleted: false,
            reason: 'protected',
            message: 'This configuration cannot be deleted.',
        });

        await vm.performDelete(stored);

        expect(alerts).toHaveLength(1);
        expect(alerts[0].title).toBe('Protected configuration');
        expect(alerts[0].text).toBe('This configuration cannot be deleted.');
        expect(invalidate).not.toHaveBeenCalled();
    });
});

describe('what the host is told', () => {
    it('hands the saved row to onConfigSaved', async () => {
        const onConfigSaved = vi.fn();
        const vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            onConfigSaved,
        });
        respondWith(200, { configid: 'new-id', name: 'N' });

        await vm.saveConfigEdit();

        expect(onConfigSaved).toHaveBeenCalledWith({ configid: 'new-id', name: 'N' });
    });

    it('calls onConfigSaved with no argument after a delete', async () => {
        const onConfigSaved = vi.fn();
        const vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            onConfigSaved,
        });
        respondWith(200, { deleted: true });

        await vm.performDelete({ configid: 'x', name: 'N' });

        expect(onConfigSaved).toHaveBeenCalledTimes(1);
        expect(onConfigSaved.mock.calls[0]).toEqual([]);
    });

    it('does not throw without a host callback', async () => {
        const vm = new ImporterConfigurationViewModel({ rendererConfigs: ko.observableArray([]) });
        respondWith(200, { configid: 'x' });
        await expect(vm.saveConfigEdit()).resolves.toBeUndefined();
    });
});

describe('startNew and initialName', () => {
    it('opens the panel for a new configuration', () => {
        const vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            startNew: true,
        });
        expect(vm.showConfigurationPanel()).toBe(true);
        expect(vm.editConfigurationId()).toBeUndefined();
    });

    it('prefills the name after the reset', () => {
        const vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            startNew: true,
            initialName: 'XRF canal',
        });
        expect(vm.configurationName()).toBe('XRF canal');
    });

    it('leaves the panel closed by default', () => {
        const vm = new ImporterConfigurationViewModel({ rendererConfigs: ko.observableArray([]) });
        expect(vm.showConfigurationPanel()).toBeFalsy();
    });

    it('prefills the name without opening the panel when startNew is absent', () => {
        const vm = new ImporterConfigurationViewModel({
            rendererConfigs: ko.observableArray([]),
            initialName: 'X',
        });
        expect(vm.configurationName()).toBe('X');
        expect(vm.showConfigurationPanel()).toBeFalsy();
    });
});
