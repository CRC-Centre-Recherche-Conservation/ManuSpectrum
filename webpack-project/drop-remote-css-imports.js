/* eslint-disable */

/**
 * Removes remote `@import`s from the emitted stylesheets. Arches' `app.css`
 * (reached from `css/main`, the Reference Data Manager page) imports Open Sans
 * from Google Fonts; the same font already ships locally with `css/arches`.
 * Remove this plugin when `CoreStylesheetRemoteImportTests` in
 * tests/test_arches_pins.py reports that core no longer imports it.
 */
const postcss = require('postcss');

const REMOTE = /^(?:https?:)?\/\//i;

function importTarget(params) {
    const match = /^\s*(?:url\(\s*)?(?:"([^"]*)"|'([^']*)'|([^\s)"']+))/i.exec(params);
    return match ? (match[1] ?? match[2] ?? match[3]) : '';
}

function dropRemoteImports(css) {
    const dropped = [];
    const root = postcss.parse(css);
    root.walkAtRules('import', (rule) => {
        if (rule.parent !== root) return;
        const target = importTarget(rule.params);
        if (REMOTE.test(target)) {
            dropped.push(target);
            rule.remove();
        }
    });
    return dropped.length ? { css: root.toString(), dropped } : { css, dropped };
}

class DropRemoteCssImportsPlugin {
    apply(compiler) {
        const { Compilation, sources } = compiler.webpack;
        compiler.hooks.thisCompilation.tap('DropRemoteCssImportsPlugin', (compilation) => {
            compilation.hooks.processAssets.tap(
                { name: 'DropRemoteCssImportsPlugin', stage: Compilation.PROCESS_ASSETS_STAGE_OPTIMIZE },
                () => {
                    for (const asset of compilation.getAssets()) {
                        if (!asset.name.endsWith('.css') || asset.name.startsWith('css/css/')) continue;
                        const source = asset.source.source().toString();
                        const { css, dropped } = dropRemoteImports(source);
                        if (dropped.length) compilation.updateAsset(asset.name, new sources.RawSource(css));
                    }
                },
            );
        });
    }
}

module.exports = { dropRemoteImports, DropRemoteCssImportsPlugin };
