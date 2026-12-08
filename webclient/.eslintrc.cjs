module.exports = {
  root: true,
  // Build output and dependencies are not lint targets.
  ignorePatterns: ['dist/', 'node_modules/'],
  extends: [
    'eslint:recommended',
    'plugin:@typescript-eslint/recommended',
    'plugin:svelte/recommended'
  ],
  parser: '@typescript-eslint/parser',
  plugins: ['@typescript-eslint'],
  parserOptions: {
    sourceType: 'module',
    ecmaVersion: 2020,
    extraFileExtensions: ['.svelte']
  },
  env: {
    browser: true,
    es2017: true,
    node: true
  },
  rules: {
    // TypeScript already resolves globals, and `no-undef` reports type-only
    // names such as `EventListener` that exist in the DOM lib but not at runtime.
    'no-undef': 'off',
    // The existing codebase uses `any` in a number of IPC/API boundary types.
    // Keep the rule visible without blocking the lint gate while that is cleaned up.
    '@typescript-eslint/no-explicit-any': 'warn',
    // Several components accept `componentId`/`title` as part of their public
    // props even though they do not read them. Allow underscore-prefixed
    // intentionally-unused arguments and keep the rest as warnings.
    '@typescript-eslint/no-unused-vars': [
      'warn',
      { argsIgnorePattern: '^_', varsIgnorePattern: '^_', caughtErrors: 'none' }
    ],
    // `ElText` intentionally renders arbitrary markup from its `text` prop.
    'svelte/no-at-html-tags': 'warn',
    // Svelte compiler a11y diagnostics are warnings; keep real compile errors
    // as lint errors without turning every a11y warning into a failure.
    'svelte/valid-compile': ['error', { ignoreWarnings: true }]
  },
  overrides: [
    {
      files: ['*.svelte'],
      parser: 'svelte-eslint-parser',
      parserOptions: {
        parser: '@typescript-eslint/parser'
      }
    }
  ]
}
