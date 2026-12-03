/**
 * Vitest unit spec — parentResolver.js `_linkToProject`: the answer of
 * link-to-project is read and a refusal is shown on the parent group.
 */

import { describe, it, expect, vi, afterEach } from 'vitest';
import ko from 'knockout';

vi.mock('arches', () => ({
    default: {
        translations: {
            biblissimaArkNaan: '12148',
            biblissimaLinkRefused: 'Refused: not allowed to edit this project.',
            biblissimaLinkFailed: 'The record could not be added.',
        },
    },
}));

import ParentResolver from './parentResolver.js';

function makeResolver() {
    return new ParentResolver({
        cart: ko.observableArray([]),
        projectId: 'project-1',
        isComponent: true,
        getCSRFToken: () => 'token',
        createResource: vi.fn(),
    });
}

function makeGroup(mode = 'matched') {
    return {
        state: ko.observable('resolved'),
        resolvedResourceId: ko.observable('doc-1'),
        resolutionMode: ko.observable(mode),
        errorMessage: ko.observable(''),
    };
}

describe('parentResolver._linkToProject', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    it('shows no message when the link is accepted', async () => {
        const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
        vi.stubGlobal('fetch', fetchMock);
        const group = makeGroup();

        await makeResolver()._linkToProject(group);

        expect(fetchMock).toHaveBeenCalledOnce();
        expect(group.errorMessage()).toBe('');
        expect(group.state()).toBe('resolved');
    });

    it('shows the refusal on the group on a 403 and keeps the parent resolved', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 403 }));
        const group = makeGroup();

        await makeResolver()._linkToProject(group);

        expect(group.errorMessage()).toBe('Refused: not allowed to edit this project.');
        expect(group.state()).toBe('resolved');
        expect(group.resolvedResourceId()).toBe('doc-1');
    });

    it('shows the generic failure on another error status', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 500 }));
        const group = makeGroup();

        await makeResolver()._linkToProject(group);

        expect(group.errorMessage()).toBe('The record could not be added.');
    });

    it('handles a network error without throwing', async () => {
        vi.spyOn(console, 'warn').mockImplementation(() => {});
        vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
        const group = makeGroup();

        await expect(makeResolver()._linkToProject(group)).resolves.toBeUndefined();

        expect(group.errorMessage()).toBe('The record could not be added.');
    });

    it('clears an earlier error when a suggestion or a manual pick resolves the parent', async () => {
        vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200 }));
        const stale = () => ({
            state: ko.observable('error'),
            resolvedResourceId: ko.observable(null),
            resolvedDisplayname: ko.observable(''),
            resolutionMode: ko.observable(null),
            enrichExisting: ko.observable(false),
            errorMessage: ko.observable('entity/Q1 → 502'),
        });
        const matched = stale();
        const picked = stale();

        await makeResolver().useMatch(matched, { resourceId: 'doc-1', displayname: 'A' });
        await makeResolver().pickManual(picked, 'doc-2', 'B');

        expect(matched.state()).toBe('resolved');
        expect(matched.errorMessage()).toBe('');
        expect(picked.state()).toBe('resolved');
        expect(picked.errorMessage()).toBe('');
    });

    it('does not call the endpoint for a parent created in this run', async () => {
        const fetchMock = vi.fn();
        vi.stubGlobal('fetch', fetchMock);

        await makeResolver()._linkToProject(makeGroup('created'));

        expect(fetchMock).not.toHaveBeenCalled();
    });
});
