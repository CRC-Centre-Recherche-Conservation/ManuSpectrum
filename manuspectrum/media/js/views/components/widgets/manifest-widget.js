import ko from 'knockout';
import $ from 'jquery';
import 'dropzone';  
import uuid from 'uuid';
import 'bindings/select2-query';
import 'bindings/dropzone';
import 'views/components/iiif-viewer';
import WidgetViewModel from 'viewmodels/widget';
import arches from 'arches';
import { iiifManifestUrl } from 'utils/manifest-link';
import {
    listParams,
    listResults,
    createdOption,
    queueFiles,
    isAcceptedFile,
    acceptedFilesOption,
    canCreate,
    buildCreateForm
} from 'utils/manifest-create';
import manifestWidgetTemplate from 'templates/views/components/widgets/manifest-widget.htm';

const viewModel = function(params) {
    const self = this;

    params.configKeys = ['defaultManifest'];
    WidgetViewModel.apply(this, [params]);

    self.state = params.state || 'form';
    self.hideEmptyNodes = params.hideEmptyNodes || false;

    self.manifest = ko.observable();
    self.manifestId = ko.observable();
    self.manifestUrl = ko.observable();
    self.manifestData = ko.observable();
    self.manifestLabel = ko.observable();
    self.manifestDescription = ko.observable();
    self.manifestThumbnail = ko.observable();

    self.loading = ko.observable(false);
    self.manifestError = ko.observable(false);
    self.errorMessage = ko.observable('');

    self.showCreatePanel = ko.observable(false);
    self.newManifestTitle = ko.observable('');
    self.newManifestDescription = ko.observable('');
    self.isUploading = ko.observable(false);
    self.uploadError = ko.observable('');
    self.queuedFiles = ko.observableArray([]);
    self.formatRefused = ko.observable(false);
    self.canCreate = ko.pureComputed(function() {
        return canCreate({
            title: self.newManifestTitle(),
            files: self.queuedFiles(),
            busy: self.isUploading()
        });
    });

    self.transactionId = uuid.generate();
    self.uniqueId = uuid.generate();
    self.uniqueidClass = ko.pureComputed(function() {
        return "unique_id_" + self.uniqueId;
    });

    self.defaultManifest = self.config.defaultManifest;

    self.manifestSelectConfig = {
        value: self.manifest,
        clickBubble: true,
        disabled: self.disabled,
        multiple: false,
        placeholder: arches.translations.manifestSelectPlaceholder,
        allowClear: true,
        minimumResultsForSearch: 0,
        minimumInputLength: 0,
        tags: true,

        ajax: {
            // Reversed per language: every Arches route lives under a prefix,
            // and a bare path would cost a redirect on each keystroke.
            url: arches.urls.iiifmanifest,
            dataType: 'json',
            delay: 250,
            data: listParams,
            processResults: listResults,
            cache: false
        },

        templateResult: function(item) {
            if (item.loading) return item.text;
            if (item.newTag) {
                return $('<div>').append(
                    $('<i>').addClass('fa fa-plus').css('margin-right', '5px')
                ).append($('<span>').text(item.text));
            }
            if (!item.manifest) return item.text;

            const $result = $('<div>');
            $result.append($('<strong>').text(item.manifest.label || 'IIIF Manifest'));
            if (item.manifest.description) {
                $result.append($('<br>'));
                $result.append($('<small>').css('color', '#999').text(item.manifest.description));
            }
            if (item.manifest.url) {
                $result.append($('<br>'));
                $result.append($('<small>').css('color', '#ccc').text(item.manifest.url));
            }
            return $result;
        },

        templateSelection: function(item) {
            if (item.manifest) {
                return item.manifest.label || item.text;
            }
            if (item.newTag && item.id) {
                return item.id;
            }
            return item.text;
        },

        createTag: function(params) {
            const term = params.term.trim();
            if (term === '') return null;
            if (term.startsWith('http://') || term.startsWith('https://')) {
                return { id: term, text: arches.translations.manifestUseUrl + ' ' + term, newTag: true };
            }
            return null;
        },

        language: {
            noResults: function() {
                return arches.translations.manifestNoResults;
            },
            searching: function() {
                return arches.translations.manifestSearching;
            },
            loadingMore: function() {
                return arches.translations.manifestLoadingMore;
            },
            errorLoading: function() {
                return arches.translations.manifestErrorLoading;
            }
        }
    };

    self._lastManifestValue = null;
    self.disposables.push(self.manifest.subscribe(function(newValue) {
        if (newValue === self._lastManifestValue) return;
        self._lastManifestValue = newValue;

        if (newValue) {
            self.manifestUrl(newValue);
            self.loadManifestData(newValue)
                .then(() => self.updateValue())
                .catch(() => self.updateValue());
        } else {
            self.clearManifest();
        }
    }));

    self.loadManifestFromId = function(manifestId) {
        self.loading(true);
        self.manifestError(false);
        // Language-neutral on purpose: this value is written to the tile and
        // read back by ManifestDataType, which stores manifests as bare
        // /manifest/{uuid}. Do not swap it for a reversed URL.
        var manifestPath = '/manifest/' + manifestId;
        self.manifestUrl(manifestPath);
        self.manifestId(manifestId);
        self.loadManifestData(manifestPath)
            .catch(function() {
                self.manifestError(true);
                self.errorMessage('Unable to load manifest');
                self.loading(false);
            });
    };

    self.quickValidateUrl = function(url) {
        if (!url) return { valid: false, error: 'URL is required' };
        if (url.startsWith('/')) return { valid: true };
        try {
            new URL(url);
            return { valid: true };
        } catch {
            return { valid: false, error: 'Invalid URL format' };
        }
    };

    self.loadManifestData = function(url) {
        if (!url) return Promise.reject('No URL provided');

        const validation = self.quickValidateUrl(url);
        if (!validation.valid) {
            self.manifestError(true);
            self.errorMessage(validation.error);
            return Promise.reject(validation.error);
        }

        self.loading(true);
        self.manifestError(false);
        self.errorMessage('');

        return fetch(url, {
            method: 'GET',
            headers: { 'Accept': 'application/json' },
            mode: 'cors'
        })
            .then(response => {
                if (!response.ok) {
                    let message = `Unable to load manifest (HTTP ${response.status}).`;
                    if (response.status === 404) message = 'Manifest not found.';
                    if (response.status === 403) message = 'Access forbidden.';
                    if (response.status >= 500) message = 'Server error.';
                    throw new Error(message);
                }
                return response.json();
            })
            .then(data => {
                self.manifestData(data);

                const label = self.getManifestValue(data, 'label');
                const description = self.getManifestValue(data, 'description') || self.getManifestValue(data, 'summary');
                const thumbnail = self.getThumbnail(data);

                self.manifestLabel(label || 'IIIF Manifest');
                self.manifestDescription(description || '');
                self.manifestThumbnail(thumbnail || '');
                self.loading(false);
                return data;
            })
            .catch(error => {
                self.manifestError(true);
                let friendlyMessage = error.message;
                if (error.name === 'TypeError' && error.message.includes('Failed to fetch')) {
                    friendlyMessage = 'Unable to connect to the manifest URL. This might be a CORS or network issue.';
                }
                self.errorMessage(friendlyMessage);
                self.loading(false);
                throw error;
            });
    };

    self.getManifestValue = function(manifest, property) {
        if (!manifest) return '';
        const value = manifest[property];
        if (!value) return '';

        if (typeof value === 'object' && !Array.isArray(value)) {
            const lang = value['en'] || value['none'] || Object.values(value)[0];
            if (Array.isArray(lang)) return lang[0] || '';
            return lang || '';
        }

        if (Array.isArray(value) && value[0]) {
            if (typeof value[0] === 'object' && value[0]['@value']) return value[0]['@value'];
            return value[0];
        }

        if (typeof value === 'string') return value;
        return '';
    };

    self.getThumbnail = function(manifest) {
        if (!manifest) return '';

        if (manifest.thumbnail) {
            if (typeof manifest.thumbnail === 'string') return manifest.thumbnail;
            if (manifest.thumbnail['@id'] || manifest.thumbnail['id']) {
                return manifest.thumbnail['@id'] || manifest.thumbnail['id'];
            } else if (Array.isArray(manifest.thumbnail) && manifest.thumbnail[0]) {
                const thumb = manifest.thumbnail[0];
                return thumb['@id'] || thumb['id'] || thumb;
            }
        }

        if (manifest.sequences?.[0]?.canvases?.[0]) {
            const firstCanvas = manifest.sequences[0].canvases[0];
            if (firstCanvas.thumbnail) {
                if (typeof firstCanvas.thumbnail === 'string') return firstCanvas.thumbnail;
                if (firstCanvas.thumbnail['@id']) return firstCanvas.thumbnail['@id'];
            }
            if (firstCanvas.images?.[0]?.resource?.['@id']) {
                const imageUrl = firstCanvas.images[0].resource['@id'];
                return imageUrl.includes('/full/full/')
                    ? imageUrl.replace('/full/full/', '/full/200,/')
                    : imageUrl;
            }
        }

        if (manifest.items?.[0]?.thumbnail?.[0]) {
            return manifest.items[0].thumbnail[0].id;
        }

        return '';
    };

    self.updateValue = function() {
        self.value(self.manifestUrl() || null);
    };

    self.clearManifest = function() {
        self.manifest(null);
        self.manifestId(null);
        self.manifestUrl(null);
        self.manifestData(null);
        self.manifestLabel(null);
        self.manifestDescription(null);
        self.manifestThumbnail(null);
        self.value(null);
        self.manifestError(false);
        self.errorMessage('');
    };

    self.openCreatePanel = function() {
        self.uploadError('');
        self.formatRefused(false);
        self.showCreatePanel(true);
    };

    self.closeCreatePanel = function() {
        if (self.isUploading()) return;
        self.showCreatePanel(false);
        self.formatRefused(false);
        self.newManifestTitle('');
        self.newManifestDescription('');
        self.uploadError('');
        self.isUploading(false);
        self.queuedFiles([]);
        if (self.dropzone) {
            self.dropzone.removeAllFiles(true);
        }
    };

    self.addFile = function(file) {
        if (self.isUploading()) return;
        if (isAcceptedFile(file)) {
            self.queuedFiles(queueFiles(self.queuedFiles(), [file]));
            self.uploadError('');
        } else {
            self.formatRefused(true);
        }
    };

    self.onTitleKeydown = function(data, event) {
        // Knockout hands a jQuery event, which does not copy `isComposing`.
        const native = event.originalEvent || event;
        if (event.key !== 'Enter' || native.isComposing || event.keyCode === 229) return true;
        event.preventDefault();
        self.createManifest();
        return false;
    };

    self.removeFile = function(file) {
        self.queuedFiles.remove(file);
    };

    self.createManifest = function() {
        const formData = buildCreateForm({
            title: self.newManifestTitle(),
            description: self.newManifestDescription(),
            files: self.queuedFiles(),
            transactionId: self.transactionId,
            busy: self.isUploading()
        });
        if (!formData) return;

        self.isUploading(true);
        self.uploadError('');

        $.ajax({
            type: "POST",
            url: arches.urls.manifest_manager,
            data: formData,
            cache: false,
            processData: false,
            contentType: false,
            success: function(response) {
                if (!response || !response.url) {
                    self.isUploading(false);
                    self.uploadError(arches.translations.manifestCreateError);
                    return;
                }
                const title = self.newManifestTitle().trim();
                self.isUploading(false);
                self.closeCreatePanel();

                // manifest_manager already created the DB record: the select
                // gets its option and its selection here, the form value and
                // the preview below.
                const option = createdOption(response, title);
                const $select = $('#manifest-select-' + self.uniqueId);
                if ($select.find('option').filter(function() { return this.value === option.id; }).length === 0) {
                    $select.append(new Option(option.text, option.id, true, true));
                }
                self._lastManifestValue = response.url;
                self.manifest(response.url);
                self.manifestUrl(response.url);
                self.manifestLabel(response.label || title || 'IIIF Manifest');
                self.manifestDescription(response.description || '');
                self.value(response.url);

                // Load full manifest data for thumbnail preview
                self.loadManifestData(response.url).catch(function() {});
            },
            error: function(response) {
                self.isUploading(false);
                self.uploadError(
                    (response.responseJSON && response.responseJSON.message) ||
                    arches.translations.manifestCreateError
                );
            }
        });
    };

    self.dropzoneOptions = {
        url: "arches.urls.root",
        dictDefaultMessage: '',
        autoProcessQueue: false,
        uploadMultiple: true,
        acceptedFiles: acceptedFilesOption,
        createImageThumbnails: false,
        autoQueue: false,
        clickable: ".fileinput-create-button." + self.uniqueidClass(),
        previewsContainer: '#hidden-dz-manifest-previews-' + self.uniqueId,
        init: function() {
            self.dropzone = this;
            this.on("addedfile", self.addFile);
            this.on("error", function(file, error) {
                file.error = error;
            });
            // Hide Dropzone's auto-generated default message button
            var dzMessage = this.element.querySelector('.dz-default.dz-message');
            if (dzMessage) dzMessage.style.display = 'none';
        }
    };

    self.manifestDisplayUrl = ko.pureComputed(function() {
        // Show the canonical IIIF id from the JSON if available (original external URL)
        var data = self.manifestData();
        if (data) {
            var canonical = data.id || data['@id'];
            if (canonical && canonical.startsWith('http')) return canonical;
        }
        // Fallback: reconstruct full URL from relative path
        var url = self.manifestUrl();
        if (url && url.startsWith('/')) return location.origin + url;
        return url || '';
    });

    // Report link: the IIIF URL of a local manifest, whatever @id its JSON carries.
    self.manifestReportUrl = ko.pureComputed(function() {
        return iiifManifestUrl(self.manifestUrl(), location.origin) || self.manifestDisplayUrl();
    });

    self.displayValue = ko.pureComputed(function() {
        if (self.state === 'report') {
            return self.manifestReportUrl() || self.value() || '';
        }
        return self.manifestLabel() || self.manifestDisplayUrl() || '';
    });

    if (self.value()) {
        const valueStr = ko.unwrap(self.value());
        if (self.state === 'report') {
            self.manifestUrl(valueStr);
            if (valueStr) self.loadManifestData(valueStr).catch(() => {
                self.manifestLabel('IIIF Manifest');
            });
        } else {
            try {
                if (valueStr.match(/^[0-9a-f-]{36}$/i)) {
                    self.loadManifestFromId(valueStr);
                } else {
                    self.manifestUrl(valueStr);
                    self.manifest(valueStr);
                    self.loadManifestData(valueStr);
                }
            } catch {
                self.manifestUrl(valueStr);
                self.manifest(valueStr);
                self.loadManifestData(valueStr);
            }
        }
    }
};

ko.components.register('manifest-widget', {
    viewModel: viewModel,
    template: manifestWidgetTemplate
});

export default viewModel;
