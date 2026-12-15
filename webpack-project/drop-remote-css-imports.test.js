/* eslint-disable */

import { describe, it, expect, vi } from 'vitest';

const { dropRemoteImports, DropRemoteCssImportsPlugin } = require('./drop-remote-css-imports');

describe('dropRemoteImports', () => {
    it.each([
        ['@import url(//fonts.googleapis.com/css?family=Open+Sans:300,400);', '//fonts.googleapis.com/css?family=Open+Sans:300,400'],
        ['@import url("https://x.test/a.css");', 'https://x.test/a.css'],
        ["@import url('http://x.test/a.css');", 'http://x.test/a.css'],
        ['@import url( HTTPS://x.test/a.css );', 'HTTPS://x.test/a.css'],
        ['@import "//x.test/a.css";', '//x.test/a.css'],
        ["@import 'https://x.test/a.css' screen;", 'https://x.test/a.css'],
    ])('drops %s', (line, target) => {
        const result = dropRemoteImports(`${line}\na{b:c}`);
        expect(result.dropped).toEqual([target]);
        expect(result.css).not.toContain('@import');
        expect(result.css).toContain('a{b:c}');
    });

    it('keeps local imports and declaration urls, and returns the same string', () => {
        const css = '@import url(app.css);\n@import "../fonts/x.css";\na{background:url(https://x.test/i.png)}';
        const result = dropRemoteImports(css);
        expect(result.dropped).toEqual([]);
        expect(result.css).toBe(css);
    });

    it('drops only the remote ones among several', () => {
        const result = dropRemoteImports('@import url(app.css);@import url(//x.test/a.css);');
        expect(result.dropped).toEqual(['//x.test/a.css']);
        expect(result.css).toContain('@import url(app.css)');
    });
});

describe('DropRemoteCssImportsPlugin', () => {
    function run(assets) {
        const updateAsset = vi.fn();
        let tapped;
        const compilation = {
            hooks: { processAssets: { tap: (_options, fn) => (tapped = fn) } },
            getAssets: () => Object.entries(assets).map(([name, text]) => ({ name, source: { source: () => text } })),
            updateAsset,
        };
        const compiler = {
            webpack: {
                Compilation: { PROCESS_ASSETS_STAGE_OPTIMIZE: 100 },
                sources: { RawSource: class { constructor(text) { this.text = text; } } },
            },
            hooks: { thisCompilation: { tap: (_name, fn) => fn(compilation) } },
        };
        new DropRemoteCssImportsPlugin().apply(compiler);
        tapped();
        return updateAsset;
    }

    it('updates only css assets outside css/css/ that hold a remote import', () => {
        const remote = '@import url(//x.test/a.css);a{b:c}';
        const updateAsset = run({
            'css/main.abc.css': remote,
            'css/css/main.abc.css': remote,
            'js/main.abc.js': remote,
            'css/clean.abc.css': 'a{b:c}',
        });
        expect(updateAsset).toHaveBeenCalledTimes(1);
        expect(updateAsset.mock.calls[0][0]).toBe('css/main.abc.css');
        expect(updateAsset.mock.calls[0][1].text).toBe('a{b:c}');
    });
});
