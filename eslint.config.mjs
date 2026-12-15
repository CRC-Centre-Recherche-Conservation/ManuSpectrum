
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

import globals from "globals";
import js from "@eslint/js";
import pluginVue from 'eslint-plugin-vue';
import tseslint from 'typescript-eslint';
import eslintConfigPrettier from "eslint-config-prettier";

import vueESLintParser from 'vue-eslint-parser';

// The app directory is named in the generated frontend metadata, which webpack
// and vitest already read. Hard-coding it here would be the one config that
// stops following a rename.
const projectRoot = path.dirname(fileURLToPath(import.meta.url));
const metadataPath = path.join(
    projectRoot,
    'frontend_configuration',
    'webpack-metadata.json'
);

// `APP_RELATIVE_PATH` in the metadata is relative to the directory Django was
// started from, so it is only usable when that was the repo root. `APP_ROOT`
// is absolute: resolve the app directory from it.
let APP_RELATIVE_PATH;
try {
    const { APP_ROOT } = JSON.parse(fs.readFileSync(metadataPath, 'utf-8'));
    APP_RELATIVE_PATH = path.relative(projectRoot, APP_ROOT);
} catch {
    // Generated, and gitignored: a fresh clone has none until the Django check
    // writes it. Say so, rather than let ENOENT surface from a lint run.
    throw new Error(
        `${metadataPath} is missing. It is generated — run ` +
            '`python manage.py check` before linting.'
    );
}

const PUBLIC_PAGE_IMPORT_PATHS = [
        "knockout",
        "jquery",
        "arches",
        {
            "name": "uuid",
            "message": "Arches aliases `uuid` to uuidjs in webpack; import the uuid package from `uuid-esm`.",
        },
    ];

const PUBLIC_PAGE_IMPORT_PATTERNS = [
        {
            "regex": "^(bindings|viewmodels|views|templates)/",
            "message": "Knockout-side modules are not available to public Vue pages.",
        },
        {
            "regex": "^utils/(renderer-cache|summary-popup)$",
            "message": "This module imports Knockout; public Vue pages cannot use it.",
        },
    ];

const LOCAL_ONLY_MESSAGE = "A local reference never leaves the browser.";

const LOCAL_ONLY_GLOBALS = [
    "fetch",
    "XMLHttpRequest",
    "localStorage",
    "sessionStorage",
    "indexedDB",
    "WebSocket",
    "EventSource",
].map((name) => ({ name, "message": LOCAL_ONLY_MESSAGE }));

const LOCAL_ONLY_PROPERTIES = [
    ["navigator", "sendBeacon"],
    ["window", "fetch"],
    ["window", "localStorage"],
    ["window", "sessionStorage"],
].map(([object, property]) => ({ object, property, "message": LOCAL_ONLY_MESSAGE }));

export default [
    js.configs.recommended,
    ...pluginVue.configs['flat/recommended'],
    ...tseslint.configs.recommended,
    eslintConfigPrettier,
    {
        "languageOptions": {
            "globals": {
                ...globals.browser,
            },
            "parser": vueESLintParser,
            "parserOptions": {
                "ecmaVersion": 11,
                "sourceType": "module",
                "requireConfigFile": false,
                "parser": {
                    "ts": "@typescript-eslint/parser"
                }
            },
        },
        "rules": {
            "@typescript-eslint/no-unused-vars": [
                "error", { 
                    "argsIgnorePattern": "^_", 
                    "varsIgnorePattern": "^_",
                    "caughtErrorsIgnorePattern": "^_",
                }
            ],
            "semi": ["error", "always"],
        },
    },
    {
        // The KnockoutJS tree. Webpack aliases these imports rather than
        // resolving them through node_modules, and the page supplies jQuery and
        // AMD's `define` as globals — neither is imported, so both read as
        // undefined here.
        //
        // `const self = this` is the idiom every viewmodel in this tree is
        // written in, and Knockout's binding callbacks need it; flagging it
        // would report 14 deliberate uses as mistakes.
        "files": [`${APP_RELATIVE_PATH}/media/js/**/*.js`],
        "languageOptions": {
            "globals": {
                ...globals.browser,
                ...globals.jquery,
                ...globals.amd,
            },
        },
        "rules": {
            "@typescript-eslint/no-this-alias": "off",
            "no-restricted-imports": ["error", {
                "patterns": [{
                    "regex": "^@/manuspectrum/pages/",
                    "message": "Load a public page with import() from its shim: a static import is pulled into every admin entry.",
                }],
            }],
        },
    },
    {
        // Public Vue pages run without the Knockout runtime: none of its
        // modules may reach their bundle.
        "files": [`${APP_RELATIVE_PATH}/src/manuspectrum/pages/**/*.{ts,vue}`],
        "rules": {
            "no-restricted-imports": ["error", {
                "paths": PUBLIC_PAGE_IMPORT_PATHS,
                "patterns": PUBLIC_PAGE_IMPORT_PATTERNS,
            }],
        },
    },
    {
        // A local reference file never leaves the browser: no request, no storage.
        "files": [`${APP_RELATIVE_PATH}/src/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/**/*.{ts,vue}`],
        // Specs spy on these very APIs to prove they are never called.
        "ignores": [`${APP_RELATIVE_PATH}/src/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/**/*.spec.ts`],
        "rules": {
            "no-restricted-imports": ["error", {
                "paths": PUBLIC_PAGE_IMPORT_PATHS,
                "patterns": [
                    ...PUBLIC_PAGE_IMPORT_PATTERNS,
                    {
                        "regex": "^@/manuspectrum/pages/AnalysisExplorer/api/",
                        "message": LOCAL_ONLY_MESSAGE,
                    },
                    {
                        "regex": "^@/manuspectrum/public/safe-storage",
                        "message": LOCAL_ONLY_MESSAGE,
                    },
                    {
                        "regex": "^(\\.\\./)+.*(api/|public/safe-storage)",
                        "message": LOCAL_ONLY_MESSAGE,
                    },
                ],
            }],
            "no-restricted-globals": ["error", ...LOCAL_ONLY_GLOBALS],
            "no-restricted-properties": ["error", ...LOCAL_ONLY_PROPERTIES],
        },
    },
];
