// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import {
    PAGE_SIZE,
    listParams,
    listResults,
    createdOption,
    queueFiles,
    isAcceptedFile,
    acceptedFilesOption,
    ACCEPTED_EXTENSIONS,
    canCreate,
    buildCreateForm,
} from './manifest-create.js';

const image = (name, type = 'image/png', size = 3) => {
    const file = new window.File(['x'.repeat(size)], name, {
        type,
        lastModified: 1,
    });
    return file;
};

describe('listParams', () => {
    it('asks for consecutive pages of the core route', () => {
        expect(
            [1, 2, 3].map((page) => listParams({ term: 'a', page }).start),
        ).toEqual([0, 20, 40]);
        expect(listParams({ term: 'a', page: 2 })).toEqual({
            query: 'a',
            start: 20,
            limit: PAGE_SIZE,
        });
    });

    it('starts at page 1 when select2 sends none', () => {
        expect(listParams({ term: 'a' }).start).toBe(0);
    });
});

describe('listResults', () => {
    it('maps the core answer and its `more` flag', () => {
        const out = listResults({
            results: [{ url: '/manifest/1', label: 'One' }],
            more: true,
        });
        expect(out.pagination).toEqual({ more: true });
        expect(out.results[0]).toMatchObject({
            id: '/manifest/1',
            text: 'One',
        });
        expect(listResults({ results: [], more: false }).pagination.more).toBe(
            false,
        );
    });

    it('falls back to the url as text and survives an empty answer', () => {
        expect(
            listResults({ results: [{ url: '/manifest/2' }] }).results[0].text,
        ).toBe('/manifest/2');
        expect(listResults(undefined)).toEqual({
            results: [],
            pagination: { more: false },
        });
    });
});

describe('createdOption', () => {
    it('is the option select2 shows for the new manifest', () => {
        expect(
            createdOption({ url: '/manifest/9', label: 'New' }, 'x'),
        ).toEqual({ id: '/manifest/9', text: 'New' });
        expect(createdOption({ url: '/manifest/9' }, 'Typed').text).toBe(
            'Typed',
        );
    });
});

describe('queueFiles', () => {
    it('keeps images only and queues a file once', () => {
        const a = image('a.png');
        const queue = queueFiles([], [a, image('b.pdf', 'application/pdf')]);
        expect(queue).toEqual([a]);
        expect(queueFiles(queue, [image('a.png')])).toHaveLength(1);
        expect(
            queueFiles(queue, [image('a.png', 'image/png', 9)]),
        ).toHaveLength(2);
    });
});

describe('canCreate', () => {
    const files = [image('a.png')];

    it('needs a non-blank title and a file', () => {
        expect(canCreate({ title: 'T', files, busy: false })).toBe(true);
        expect(canCreate({ title: '   ', files, busy: false })).toBe(false);
        expect(canCreate({ title: '', files, busy: false })).toBe(false);
        expect(canCreate({ title: 'T', files: [], busy: false })).toBe(false);
    });

    it('refuses while a post is in flight', () => {
        expect(canCreate({ title: 'T', files, busy: true })).toBe(false);
    });
});

describe('buildCreateForm', () => {
    const base = {
        title: '  Folio 12 ',
        description: 'd',
        files: [image('a.png')],
        transactionId: 't1',
        busy: false,
    };

    it('posts the trimmed title, the description and the queued files', () => {
        const form = buildCreateForm(base);
        expect(form.get('manifest_title')).toBe('Folio 12');
        expect(form.get('manifest_description')).toBe('d');
        expect(form.getAll('files')).toHaveLength(1);
        expect(form.get('operation')).toBe('create');
        expect(form.get('transaction_id')).toBe('t1');
    });

    it('builds nothing for a blank title, an empty queue or a busy panel, and never invents a title', () => {
        expect(buildCreateForm({ ...base, title: '  ' })).toBeNull();
        expect(buildCreateForm({ ...base, files: [] })).toBeNull();
        expect(buildCreateForm({ ...base, busy: true })).toBeNull();
        expect(buildCreateForm(base).get('manifest_title')).not.toBe(
            'Untitled manifest',
        );
    });
});

describe('accepted extensions', () => {
    it('follow the server list, case-insensitively, whatever the MIME type', () => {
        ['a.jpg', 'a.JPEG', 'a.tif', 'a.TIFF', 'a.png'].forEach((name) =>
            expect(isAcceptedFile({ name })).toBe(true),
        );
        ['a.pdf', 'a.gif', 'png'].forEach((name) =>
            expect(isAcceptedFile({ name, type: 'image/png' })).toBe(false),
        );
        expect(isAcceptedFile(undefined)).toBe(false);
    });

    it('build Dropzone acceptedFiles', () => {
        expect(acceptedFilesOption.split(',')).toEqual(ACCEPTED_EXTENSIONS);
    });
});
