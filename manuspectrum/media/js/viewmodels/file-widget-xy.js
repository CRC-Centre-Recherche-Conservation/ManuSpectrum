import ko from 'knockout';
import $ from 'jquery';
import arches from 'arches';
import FileWidgetViewModel from 'viewmodels/file-widget';
import XyParser from 'utils/xy-parser';
import {
    TRANSFORM_ANNOTATION_KEYS,
    TRANSFORM_TRANSLATION_KEYS,
    appliedConfig,
    applyTransforms,
    deriveAxisLabel,
    deriveXAxisLabel,
    describeChain,
    expandStoredConfig,
    expectsMissingReference,
    seriesRoles,
} from 'utils/xy-transforms';
import { BASE_VIEW, findView, sameReading, viewsFor } from 'utils/xy-views';
import { canUseLogScale } from 'utils/xy-scale';
import dispose from 'utils/dispose';
import { getRendererConfig, parseOverrides } from 'utils/renderer-cache';

const XY_RENDERER_UUID = 'e93b7b27-40d8-4141-996e-e59ff08742f3';


// Transform key -> the sentence a reader sees. Resolved here, not in
// utils/xy-transforms.js, so that module stays importable without a page and
// its specs need no translation bundle. Same split as VIEW_LABELS below.
const stepLabels = () =>
    Object.fromEntries(
        Object.entries(TRANSFORM_TRANSLATION_KEYS).map(([step, key]) => [
            step,
            arches.translations[key] || step,
        ])
    );

// The terser wording the axis puts in brackets. Untranslated keys are dropped
// rather than defaulted, so deriveAxisLabel falls back to its English
// annotation instead of printing a machine key on the chart.
const annotationLabels = () =>
    Object.fromEntries(
        Object.entries(TRANSFORM_ANNOTATION_KEYS)
            .map(([step, key]) => [step, arches.translations[key]])
            .filter(([, label]) => label)
    );

// The word a caption puts before a Savitzky-Golay window size.
const windowWord = () => arches.translations.xyStepWindow;

const FILE_COLORS = [
    '#3333ff', '#ff6633', '#33cc33', '#cc33ff', '#ffcc00',
    '#00cccc', '#ff3366', '#6633ff', '#33ccff', '#ff9933'
];

const DASH_STYLES = ['solid', 'dash', 'dot', 'dashdot'];

/**
 * Module-level registry keyed by node ID. Groups XY file entries across
 * widget instances (one per tile) so they share a single Plotly chart.
 */
const nodeChartRegistries = {};

const getOrCreateRegistry = (nodeId) => {
    if (!nodeChartRegistries[nodeId]) {
        nodeChartRegistries[nodeId] = {
            entries: ko.observableArray([]),
            hostWidget: null,
            chartTitle: ko.observable(arches.translations.data || 'Data'),
            chartTitleSize: ko.observable(24),
            chartXAxisLabel: ko.observable(
                arches.translations.xAxis || 'X'
            ),
            chartXAxisLabelSize: ko.observable(17),
            chartYAxisLabel: ko.observable(
                arches.translations.yAxis || 'Y'
            ),
            chartYAxisLabelSize: ko.observable(17),
            chartYAxisRightLabel: ko.observable(''),
            // What the configuration applied, stated under the chart. Null
            // renders as "none" rather than as nothing at all.
            processing: ko.observable(null),
            // `processing` holds one statement per file, not one chain.
            processingPerFile: ko.observable(false),
            // A parsed file lacks the reference column its configuration
            // divides by.
            referenceMissing: ko.observable(false),
            // The caption of the configuration as stored, undefined until one
            // has been read.
            configCaption: undefined,
            // The reader's lens. Always opens on the base quantity: a
            // remembered default would read as "the official view".
            selectedView: ko.observable(BASE_VIEW),
            yLog: ko.observable(false),
            // Kept apart from chartYAxisLabel, which already carries the view's
            // annotation — this is the quantity the configuration produced.
            baseYAxisLabel: ko.observable(''),
            storedConfig: ko.observable(null),
            // Descending X axis, as FTIR, NMR and XPS are conventionally plotted.
            chartXReversed: ko.observable(false),
            // The chart has one set of axes, so the first configuration to
            // arrive sets them. `mixed` records that a later one read
            // differently; `governing` is the configuration that set them.
            configId: null,
            governing: null,
            mixed: ko.observable(false)
        };
    }
    return nodeChartRegistries[nodeId];
};

/**
 * Extends FileWidgetViewModel with unified XY chart rendering in report mode.
 * Each tile's widget registers its files into a shared registry. Only the
 * first instance ("chart host") renders the Plotly chart; others contribute
 * data silently.
 */
const FileWidgetXYViewModel = function (params) {
    const self = this;

    FileWidgetViewModel.apply(this, [params]);

    this.reportXYFiles = ko.computed(() =>
        self.uploadedFiles().filter((file) => {
            const renderer = ko.unwrap(file.renderer);
            const rendererConfig = ko.unwrap(file.rendererConfig);
            return renderer === XY_RENDERER_UUID && !!rendererConfig;
        })
    );

    const nodeId = params.node ? params.node.nodeid : null;
    const registry = nodeId ? getOrCreateRegistry(nodeId) : null;

    this.isChartHost = ko.observable(false);
    if (registry && !registry.hostWidget) {
        registry.hostWidget = this;
        this.isChartHost(true);
    }

    this.xyFileEntries = registry
        ? registry.entries
        : ko.observableArray([]);
    this.chartTitle = registry ? registry.chartTitle : ko.observable('');
    this.chartTitleSize = registry
        ? registry.chartTitleSize
        : ko.observable(24);
    this.chartXAxisLabel = registry
        ? registry.chartXAxisLabel
        : ko.observable('');
    this.chartXAxisLabelSize = registry
        ? registry.chartXAxisLabelSize
        : ko.observable(17);
    this.chartYAxisLabel = registry
        ? registry.chartYAxisLabel
        : ko.observable('');
    this.chartYAxisLabelSize = registry
        ? registry.chartYAxisLabelSize
        : ko.observable(17);
    this.chartYAxisRightLabel = registry
        ? registry.chartYAxisRightLabel
        : ko.observable('');
    this.chartXReversed = registry
        ? registry.chartXReversed
        : ko.observable(false);
    this.processing = registry ? registry.processing : ko.observable(null);
    this.referenceMissing = registry
        ? registry.referenceMissing
        : ko.observable(false);
    this.selectedView = registry
        ? registry.selectedView
        : ko.observable(BASE_VIEW);
    // Display only: a logarithmic Y axis, off until the reader asks.
    this.yLog = registry ? registry.yLog : ko.observable(false);
    this.storedConfig = registry ? registry.storedConfig : ko.observable(null);
    this.mixedConfigurations = registry ? registry.mixed : ko.observable(false);

    // The lenses this instrument family supports. A hand-made configuration
    // carries no preset key and so offers the base quantity alone.
    // Labels resolved here rather than in the binding: the template has no
    // reliable access to this project's translation bundle.
    const VIEW_LABELS = {
        base: 'xyViewBase',
        'log-inverse-r': 'xyViewLogInverseR',
        'kubelka-munk': 'xyViewKubelkaMunk',
        'normalize-max': 'xyViewNormalizeMax',
        'normalize-area': 'xyViewNormalizeArea',
        'derivative-1': 'xyViewDerivative1',
        'derivative-2': 'xyViewDerivative2',
    };
    this.availableViews = ko.pureComputed(() =>
        viewsFor(self.storedConfig()).map((v) => ({
            ...v,
            label: arches.translations[VIEW_LABELS[v.key]] || v.key,
        }))
    );
    this.showViewControl = ko.pureComputed(
        () => self.availableViews().length > 1
    );
    this.currentView = ko.pureComputed(() =>
        findView(self.storedConfig(), self.selectedView())
    );

    // The axis keeps naming the measured quantity and gains a bracket saying
    // how it is being shown — "Reflectance (%) [log10(1/R)]", never "log10(1/R)"
    // alone. The reader must not lose the reference point.
    this.displayYAxisLabel = ko.pureComputed(() =>
        deriveAxisLabel(
            registry ? registry.baseYAxisLabel() : '',
            { transforms: self.currentView().transforms },
            annotationLabels()
        )
    );

    // One line stating everything applied, configuration and lens alike. Reads
    // "none applied" when neither did anything: silence must not be
    // indistinguishable from an untouched spectrum.
    this.processingNote = ko.pureComputed(() => {
        // Nothing the first configuration applied describes the whole chart any
        // more, so it is not stated as if it did.
        if (self.mixedConfigurations()) {
            return arches.translations.xyMixedConfigurations;
        }
        const view = describeChain(
            { transforms: self.currentView().transforms },
            stepLabels(), windowWord());
        // A per-file caption is parenthesised so the view reads as applied to
        // the whole chart, not to the last file named.
        const caption =
            registry && registry.processingPerFile() && view
                ? '(' + self.processing() + ')'
                : self.processing();
        const applied = [caption, view].filter(Boolean);
        return applied.length ? applied.join(' -> ') : null;
    });

    // Dropdown
    this.dropdownOpen = ko.observable(false);

    this.showFileDropdown = ko.computed(() =>
        self.xyFileEntries().length > 1
    );

    this.selectedCount = ko.computed(() =>
        self.xyFileEntries().filter((e) => e.selected()).length
    );

    this.allLoading = ko.computed(() => {
        const entries = self.xyFileEntries();
        return entries.length > 0 && entries.every((e) => e.loading());
    });

    this.hasChartData = ko.computed(() =>
        self.xyFileEntries().some((e) => e.chartData && e.chartData() !== null)
    );

    this.noFilesSelected = ko.computed(() => {
        if (self.xyFileEntries().length === 0 || self.allLoading())
            return false;
        return self.selectedCount() === 0;
    });

    this.anyError = ko.computed(() =>
        self.xyFileEntries().some((e) => e.error() && !e.loading())
    );

    // Unified Plotly traces
    this.unifiedChartData = ko.computed(() => {
        const allTraces = [];

        self.xyFileEntries().forEach((entry) => {
            if (!entry.selected() || !entry.chartData || !entry.chartData())
                return;

            const color = FILE_COLORS[entry.colorIndex % FILE_COLORS.length];
            const data = entry.chartData();

            if (data.series && Array.isArray(data.series)) {
                const roles = data.roles || [];
                data.series.forEach((s, i) => {
                    const role = roles[i];
                    if (role === 'ignore') return;

                    const trace = {
                        x: s.value,
                        y: s.count,
                        type: 'scatter',
                        mode: 'lines',
                        name: entry.fileName + ' - ' + s.name,
                        line: {
                            color: color,
                            width: 2,
                            dash: DASH_STYLES[i % DASH_STYLES.length],
                        },
                    };
                    if (role === 'yRight') {
                        trace.yaxis = 'y2';
                    }
                    allTraces.push(trace);
                });
            } else {
                allTraces.push({
                    x: data.value,
                    y: data.count,
                    type: 'scatter',
                    mode: 'lines',
                    name: entry.fileName,
                    line: { color: color, width: 2 },
                });
            }
        });

        return allTraces;
    });

    this.canLogScale = ko.pureComputed(() =>
        canUseLogScale(self.unifiedChartData())
    );
    this.toggleLogScale = () => self.yLog(!self.yLog());

    // Track computed observables for disposal
    this.disposables.push(
        this.reportXYFiles,
        this.showFileDropdown,
        this.selectedCount,
        this.allLoading,
        this.hasChartData,
        this.noFilesSelected,
        this.anyError,
        this.unifiedChartData,
        this.canLogScale
    );

    // Dropdown actions
    this.toggleDropdown = () => {
        self.dropdownOpen(!self.dropdownOpen());
    };
    this.toggleFileSelection = (entry) => {
        entry.selected(!entry.selected());
    };
    this.selectAll = () => {
        self.xyFileEntries().forEach((e) => {
            e.selected(true);
        });
    };
    this.deselectAll = () => {
        self.xyFileEntries().forEach((e) => {
            e.selected(false);
        });
    };
    this.getFileColor = (colorIndex) =>
        FILE_COLORS[colorIndex % FILE_COLORS.length];

    this._closeDropdown = (e) => {
        if (
            self.dropdownOpen() &&
            !$(e.target).closest('.xy-file-dropdown').length
        ) {
            self.dropdownOpen(false);
        }
    };

    // Register this widget's XY files into the shared registry
    this._registerFiles = () => {
        const xyFiles = self.reportXYFiles();
        if (xyFiles.length === 0 || !registry) return;

        const currentCount = registry.entries().length;

        xyFiles.forEach((file, index) => {
            const entry = {
                file: file,
                fileName:
                    ko.unwrap(file.name) ||
                    'File ' + (currentCount + index + 1),
                parsed: ko.observable(null),
                // What the parse found (null until parsed): whether the file
                // lacks the reference column its configuration divides by, and
                // the caption of the chain that ran on it.
                lacksReference: null,
                appliedCaption: null,
                colorIndex: currentCount + index,
                selected: ko.observable(true),
                loading: ko.observable(true),
                error: ko.observable(null),
                _widget: self
            };

            // Derived rather than stored: the lens is applied on the way to the
            // chart, so changing it costs one pass over an already-parsed
            // spectrum instead of a fresh download and parse.
            //
            // Attached BEFORE the entry reaches the array: pushing notifies the
            // computeds watching it, and they call chartData() straight away.
            entry.chartData = ko.pureComputed(() => {
                const parsed = entry.parsed();
                if (!parsed) return null;
                const transforms = findView(
                    registry.storedConfig(),
                    registry.selectedView()
                ).transforms;
                const seen = transforms.length
                    ? applyTransforms(parsed, { transforms: transforms })
                    : parsed;
                return seen.ys
                    ? {
                          // Carried alongside the series because the chart reads
                          // them there: the survivors of a chain no longer line
                          // up with the file's columns.
                          roles: seriesRoles(seen, registry.storedConfig()),
                          series: seen.ys.map((y, i) => ({
                              value: seen.x,
                              count: y,
                              name: seen.seriesNames[i],
                          })),
                      }
                    : {
                          value: seen.x,
                          count: seen.y,
                          name: entry.fileName,
                      };
            });

            registry.entries.push(entry);
        });

        if (self.isChartHost()) {
            $(document).on('click.xyDropdown', self._closeDropdown);
        }

        // Only load the entries this widget just added
        const all = registry.entries();
        self._loadEntryData(all.slice(all.length - xyFiles.length));
    };

    // The warning stands while any parsed file lacks the reference column its
    // configuration names. The caption is the chain that ran on the parsed
    // files when they all ran the same one, else one statement per file.
    this._refreshReferenceState = () => {
        if (!registry) return;
        const parsedEntries = registry
            .entries()
            .filter((e) => e.lacksReference !== null);
        registry.referenceMissing(parsedEntries.some((e) => e.lacksReference));
        if (registry.configCaption === undefined) return;
        if (parsedEntries.length === 0) {
            registry.processingPerFile(false);
            registry.processing(registry.configCaption);
            return;
        }
        const captions = parsedEntries.map((e) => e.appliedCaption);
        const perFile = !captions.every((c) => c === captions[0]);
        registry.processingPerFile(perFile);
        registry.processing(
            !perFile
                ? captions[0]
                : parsedEntries
                      .map(
                          (e) =>
                              e.fileName +
                              ': ' +
                              (e.appliedCaption ||
                                  arches.translations.xyProcessingNone)
                      )
                      .join('; ')
        );
    };

    // Fetch renderer config, download files, parse XY data
    this._loadEntryData = (entries) => {
        getRendererConfig(XY_RENDERER_UUID)
            .then((rendererData) => {
                const configMap = {};
                (rendererData.configs || []).forEach((cfg) => {
                    configMap[cfg.configid] = cfg;
                });

                return Promise.all(
                    entries.map((entry) => {
                        const configId = ko.unwrap(entry.file.rendererConfig);
                        const config = configMap[configId];

                        if (!config) {
                            entry.error('Configuration not found');
                            entry.loading(false);
                            return null;
                        }

                        if (
                            registry.configId &&
                            registry.configId !== config.configid &&
                            !sameReading(registry.governing, config.config)
                        ) {
                            // Two quantities cannot share one Y axis. Rather
                            // than let the first file's label describe the
                            // second's curve, the chart stops claiming a
                            // configuration — which also withdraws the view
                            // control, since Kubelka-Munk on XRF counts plots
                            // a plausible spectrum of nothing.
                            registry.mixed(true);
                            registry.storedConfig(null);
                            registry.chartYAxisLabel(arches.translations.yAxis);
                            registry.baseYAxisLabel('');
                        } else if (
                            registry.configId &&
                            registry.configId !== config.configid
                        ) {
                            // The chart title names the governing
                            // configuration's reading; a file whose
                            // configuration titles it differently leaves the
                            // axis titles to describe the chart.
                            const t =
                                config.config &&
                                config.config.display &&
                                config.config.display.chartTitle;
                            if (t && t !== registry.chartTitle()) {
                                registry.chartTitle('');
                            }
                        } else if (!registry.configId) {
                            // Recorded whatever the configuration carries: the
                            // identity is which one governs the chart, not
                            // whether it happens to bring labels.
                            registry.configId = config.configid;
                            registry.governing = config.config;
                            const d = config.config && config.config.display;
                            if (d) {
                                if (d.chartTitle)
                                    registry.chartTitle(d.chartTitle);
                                if (d.xAxisLabel)
                                    // Overridden when the file holds no
                                    // abscissa: the axis is the row position,
                                    // and naming it a physical quantity the
                                    // file cannot supply would be a claim
                                    // nothing backs.
                                    registry.chartXAxisLabel(
                                        deriveXAxisLabel(
                                            d.xAxisLabel,
                                            config.config,
                                            arches.translations.xAxisPoint
                                        )
                                    );
                                if (d.yAxisLabel)
                                    // Derived, never the stored string on its
                                    // own: the label must follow what is
                                    // actually plotted.
                                    registry.chartYAxisLabel(
                                        deriveAxisLabel(
                                            d.yAxisLabel,
                                            expandStoredConfig(config.config),
                                            annotationLabels()
                                        )
                                    );
                                registry.configCaption = describeChain(
                                    expandStoredConfig(config.config),
                                    stepLabels(), windowWord());
                                registry.processing(registry.configCaption);
                                registry.baseYAxisLabel(d.yAxisLabel || '');
                                registry.storedConfig(config.config);
                                if (d.yAxisRightLabel)
                                    registry.chartYAxisRightLabel(
                                        d.yAxisRightLabel
                                    );
                                registry.chartXReversed(!!d.xReversed);
                            }
                        }

                        return $.ajax({
                            url: entry._widget.getFileUrl(entry.file.url),
                            dataType: 'text'
                        })
                            .then((text) => ({ entry, text, config }))
                            .catch(() => {
                                entry.error('Unable to load file data');
                                entry.loading(false);
                                return null;
                            });
                    })
                );
            })
            .then((results) => {
                results.forEach((r) => {
                    if (!r) return;
                    try {
                        const fileOverrides = parseOverrides(ko.unwrap(r.entry.file.parsingOverrides));
                        const effectiveConfig = expandStoredConfig(
                            Object.assign({}, r.config.config, fileOverrides)
                        );

                        const validation = XyParser.validateContent(r.text, {
                            xColumnMode: effectiveConfig.xColumnMode,
                            xColumnIndex: effectiveConfig.xColumnIndex
                        });
                        if (!validation.valid) {
                            r.entry.error('Validation: ' + validation.error);
                            r.entry.loading(false);
                            return;
                        }

                        const rawParsed = XyParser.parse(r.text, effectiveConfig);
                        const seriesCount = Array.isArray(rawParsed?.ys)
                            ? rawParsed.ys.length
                            : 1;
                        r.entry.lacksReference = expectsMissingReference(
                            effectiveConfig,
                            seriesCount
                        );
                        r.entry.appliedCaption = describeChain(
                            appliedConfig(effectiveConfig, seriesCount),
                            stepLabels(), windowWord());

                        const parsed = applyTransforms(rawParsed, effectiveConfig);

                        r.entry.parsed(parsed);
                    } catch (e) {
                        console.error('XY parse error:', r.entry.fileName, e);
                        r.entry.error('Unable to parse file data');
                    }
                    r.entry.loading(false);
                });
                self._refreshReferenceState();
            })
            .catch((err) => {
                console.error('XY chart init failed:', err);
                entries.forEach((entry) => {
                    if (entry.loading()) {
                        entry.error('Unable to load chart configuration');
                        entry.loading(false);
                    }
                });
            });
    };

    // Cleanup on SPA navigation
    this.dispose = () => {
        if (registry) {
            registry.entries(
                registry.entries().filter((e) => e._widget !== self)
            );

            if (self.isChartHost()) {
                $(document).off('click.xyDropdown', self._closeDropdown);
                registry.hostWidget = null;
            }

            self._refreshReferenceState();

            if (registry.entries().length === 0) {
                registry.configId = null;
                registry.governing = null;
                registry.mixed(false);
                delete nodeChartRegistries[nodeId];
            }
        }

        dispose(self);
    };

    // Init
    if (params.state === 'report') {
        if (this.reportXYFiles().length > 0) {
            this._registerFiles();
        } else {
            const sub = this.reportXYFiles.subscribe((files) => {
                if (files.length > 0) {
                    sub.dispose();
                    self._registerFiles();
                }
            });
            this.disposables.push(sub);
        }
    }
};

export default FileWidgetXYViewModel;
