// @vitest-environment jsdom
/**
 * Vitest unit spec: every Knockout component the File Viewer card templates
 * mount by literal name is registered once the card module is loaded.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import process from 'node:process';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import ko from 'knockout';

vi.mock('arches', () => ({ default: { urls: {}, translations: {} } }));
vi.mock('file-renderers', () => ({ default: {} }));
vi.mock('uuid', () => ({ default: { generate: () => 'uuid' } }));
vi.mock('dropzone', () => ({ default: {} }));
vi.mock('viewmodels/card-component', () => ({ default: function () {} }));
vi.mock('viewmodels/card-multi-select', () => ({ default: function () {} }));
vi.mock('views/components/workbench', () => ({ default: function () {} }));
vi.mock('templates/views/components/cards/file-viewer.htm', () => ({
    default: '',
}));
vi.mock('templates/views/components/ms-file-license.htm', () => ({
    default: '',
}));

const readTemplate = (path) =>
    readFileSync(resolve(process.cwd(), 'manuspectrum/templates', path), 'utf8');

const cardTemplate = readTemplate('views/components/cards/file-viewer.htm');
const includes = [...cardTemplate.matchAll(/{%\s*include\s+"([^"]+)"/g)].map(
    (match) => match[1],
);
const mountedNames = [
    ...new Set(
        [cardTemplate, ...includes.map(readTemplate)].flatMap((source) =>
            [...source.matchAll(/component:\s*\{\s*name:\s*'([^']+)'/g)].map(
                (match) => match[1],
            ),
        ),
    ),
];

beforeAll(async () => {
    await import('./file-viewer.js');
});

describe('file viewer card template components', () => {
    it('mounts the ms-file-license component by name', () => {
        expect(mountedNames).toContain('ms-file-license');
    });

    it('registers every literal component the card templates mount', () => {
        expect(mountedNames.length).toBeGreaterThan(0);
        for (const name of mountedNames) {
            expect(ko.components.isRegistered(name), name).toBe(true);
        }
    });
});
