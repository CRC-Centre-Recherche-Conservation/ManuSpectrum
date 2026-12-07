// @vitest-environment jsdom
/**
 * Vitest unit spec: the create panel of the manifest widget (#439).
 *
 * Dropped images are queued, nothing is posted until « Create the manifest »,
 * a blank title never posts, a post in flight blocks a second one and the
 * panel's closing, a failure keeps the form and a success selects the manifest.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import ko from 'knockout';
import $ from 'jquery';

vi.mock('arches', () => ({
    default: {
        urls: {
            iiifmanifest: '/iiifmanifest',
            manifest_manager: '/manifest_manager',
        },
        translations: {
            manifestCreateError: 'create failed',
            manifestUseUrl: 'Use this URL:',
            manifestLoadingMore: 'more…',
            manifestErrorLoading: 'load failed',
        },
    },
}));
vi.mock('uuid', () => ({ default: { generate: () => 'uid' } }));
vi.mock('dropzone', () => ({ default: {} }));
vi.mock('bindings/select2-query', () => ({ default: {} }));
vi.mock('bindings/dropzone', () => ({ default: {} }));
vi.mock('views/components/iiif-viewer', () => ({ default: {} }));
vi.mock('templates/views/components/widgets/manifest-widget.htm', () => ({
    default: '',
}));
vi.mock('viewmodels/widget', () => ({
    default: function WidgetViewModel(params) {
        this.config = {};
        this.value = params.value || ko.observable();
        this.disabled = ko.observable(false);
        this.disposables = [];
    },
}));

let ManifestWidget;
beforeAll(async () => {
    const realRegister = ko.components.register;
    ko.components.register = (name, config) => {
        ManifestWidget = config.viewModel;
    };
    await import('./manifest-widget.js');
    ko.components.register = realRegister;
});

const image = (name) =>
    new window.File(['x'], name, { type: 'image/png', lastModified: 1 });

let ajax;
let widget;
beforeEach(() => {
    ajax = vi.spyOn($, 'ajax').mockImplementation(() => undefined);
    globalThis.fetch = vi.fn(() => Promise.reject(new Error('no network')));
    widget = new ManifestWidget({ value: ko.observable() });
    widget.openCreatePanel();
    widget.newManifestTitle('Folio 12');
    widget.newManifestDescription('about');
    widget.addFile(image('a.png'));
});

describe('manifest widget create panel', () => {
    it('queues a dropped file without posting', () => {
        expect(widget.queuedFiles()).toHaveLength(1);
        expect(ajax).not.toHaveBeenCalled();
    });

    it('refuses a file of another extension with a notice, whatever its MIME type', () => {
        widget.addFile(
            new window.File(['x'], 'scan.pdf', { type: 'image/png' }),
        );
        expect(widget.queuedFiles()).toHaveLength(1);
        expect(widget.formatRefused()).toBe(true);
        widget.addFile(image('B.TIF'));
        expect(widget.queuedFiles()).toHaveLength(2);
    });

    it('posts once however many times it is called while busy', () => {
        widget.createManifest();
        widget.createManifest();
        expect(ajax).toHaveBeenCalledTimes(1);
        const form = ajax.mock.calls[0][0].data;
        expect(form.get('manifest_title')).toBe('Folio 12');
    });

    it('posts nothing for a blank title', () => {
        widget.newManifestTitle('  ');
        widget.createManifest();
        expect(ajax).not.toHaveBeenCalled();
    });

    it('keeps title, description and queue after an error and frees the button', () => {
        widget.createManifest();
        ajax.mock.calls[0][0].error({ responseJSON: { message: 'boom' } });
        expect(widget.uploadError()).toBe('boom');
        expect(widget.newManifestTitle()).toBe('Folio 12');
        expect(widget.newManifestDescription()).toBe('about');
        expect(widget.queuedFiles()).toHaveLength(1);
        expect(widget.showCreatePanel()).toBe(true);
        expect(widget.canCreate()).toBe(true);
    });

    it('selects the created manifest, sets the value and closes the panel', () => {
        const $select = $(
            '<select id="manifest-select-uid"></select>',
        ).appendTo(document.body);
        widget.createManifest();
        ajax.mock.calls[0][0].success({
            url: '/manifest/abc',
            label: 'Folio 12',
        });
        expect(widget.value()).toBe('/manifest/abc');
        expect(widget.manifest()).toBe('/manifest/abc');
        expect($select.val()).toBe('/manifest/abc');
        expect(widget.showCreatePanel()).toBe(false);
        expect(widget.queuedFiles()).toHaveLength(0);
        $select.remove();
    });

    it('treats a 200 without a url as an error and selects nothing', () => {
        widget.createManifest();
        ajax.mock.calls[0][0].success({});
        expect(widget.uploadError()).toBe('create failed');
        expect(widget.value()).toBeFalsy();
        expect(widget.showCreatePanel()).toBe(true);
        expect(widget.queuedFiles()).toHaveLength(1);
        expect(widget.isUploading()).toBe(false);
    });

    it('refuses to close, and to queue files, while uploading', () => {
        widget.createManifest();
        widget.closeCreatePanel();
        expect(widget.showCreatePanel()).toBe(true);
        expect(widget.newManifestTitle()).toBe('Folio 12');
        widget.addFile(image('c.png'));
        expect(widget.queuedFiles()).toHaveLength(1);
    });

    it('creates on Enter in the title and lets other keys through', () => {
        const enter = { key: 'Enter', preventDefault: vi.fn() };
        expect(widget.onTitleKeydown(null, enter)).toBe(false);
        expect(enter.preventDefault).toHaveBeenCalled();
        expect(ajax).toHaveBeenCalledTimes(1);
        expect(
            widget.onTitleKeydown(null, { key: 'a', preventDefault: vi.fn() }),
        ).toBe(true);
    });

    it('lets Enter through while an input method composes the title', () => {
        const composing = {
            key: 'Enter',
            keyCode: 229,
            originalEvent: { isComposing: true },
            preventDefault: vi.fn(),
        };
        expect(widget.onTitleKeydown(null, composing)).toBe(true);
        expect(composing.preventDefault).not.toHaveBeenCalled();
        expect(ajax).not.toHaveBeenCalled();
    });

    it('queues through Dropzone\'s per-file event', () => {
        const on = vi.fn();
        widget.dropzoneOptions.init.call({ on, element: document.createElement('div') });
        expect(on).toHaveBeenCalledWith('addedfile', widget.addFile);
        expect(on).not.toHaveBeenCalledWith('addedfiles', expect.anything());
    });
});

describe('manifest widget list', () => {
    it('words its select2 messages and typed URLs from the translations', () => {
        const { language, createTag } = widget.manifestSelectConfig;
        expect(language.loadingMore()).toBe('more…');
        expect(language.errorLoading()).toBe('load failed');
        expect(createTag({ term: ' https://x.org/m.json ' }).text).toBe(
            'Use this URL: https://x.org/m.json',
        );
    });

    it('shows a typed URL as text, never as markup', () => {
        const typed = 'https://x.org/<img src=x>';
        const rendered = widget.manifestSelectConfig.templateResult(
            widget.manifestSelectConfig.createTag({ term: typed }),
        );
        expect(rendered.find('img')).toHaveLength(0);
        expect(rendered.text()).toContain(typed);
    });
});
