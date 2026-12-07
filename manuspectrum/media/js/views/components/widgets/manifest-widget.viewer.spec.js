// @vitest-environment jsdom
/**
 * Vitest unit spec: every Knockout component the manifest widget template
 * mounts by name is registered once the widget module is loaded.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import process from 'node:process';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import ko from 'knockout';

vi.mock('arches', () => ({ default: { urls: {}, translations: {} } }));
vi.mock('uuid', () => ({ default: { generate: () => 'uid' } }));
vi.mock('dropzone', () => ({ default: {} }));
vi.mock('bindings/select2-query', () => ({ default: {} }));
vi.mock('bindings/dropzone', () => ({ default: {} }));
vi.mock('templates/views/components/widgets/manifest-widget.htm', () => ({
    default: '',
}));
vi.mock('viewmodels/widget', () => ({
    default: function WidgetViewModel() {},
}));
vi.mock('arches/arches/app/media/js/views/components/iiif-viewer', () => ({
    default: function CoreIIIFViewer() {},
}));
vi.mock('utils/summary-popup', () => ({ bindLeafletSummaryPopup: vi.fn() }));
vi.mock('views/components/ms-summary-popup', () => ({}));

const templatePath = resolve(
    process.cwd(),
    'manuspectrum/templates/views/components/widgets/manifest-widget.htm',
);
const mountedNames = [
    ...readFileSync(templatePath, 'utf8').matchAll(
        /component:\s*\{\s*name:\s*'([^']+)'/g,
    ),
].map((match) => match[1]);

beforeAll(async () => {
    await import('./manifest-widget.js');
});

describe('manifest widget template components', () => {
    it('mounts the iiif-viewer component by name', () => {
        expect(mountedNames).toContain('iiif-viewer');
    });

    it('registers every component the template mounts by name', () => {
        expect(mountedNames.length).toBeGreaterThan(0);
        for (const name of mountedNames) {
            expect(ko.components.isRegistered(name), name).toBe(true);
        }
    });
});
