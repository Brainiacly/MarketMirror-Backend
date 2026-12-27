// /tests/js/site-preview.test.mjs
// Settings > Site look: the preview address carries the look and where the page links go, and the sidebar only goes with Newer.
import assert from 'node:assert/strict';
import test from './select-test.mjs';

globalThis.document = undefined;
const { previewUrl } = await import('../../admin_ui/assets/site_preview.mjs');
const settings = (url) => JSON.parse(new URL(url).searchParams.get('preview'));

test('Newer with the sidebar previews the sidebar layout', () => {
  const url = previewUrl('https://example.org/site', 'compare.html', 'modern', 'sidebar');
  assert.ok(url.startsWith('https://example.org/site/compare.html?preview='));
  assert.deepEqual(settings(url), { view: 'modern', layout: { beta: true } });
});

test('other looks never get the sidebar', () => {
  assert.deepEqual(settings(previewUrl('https://example.org/', 'index.html', 'week1', 'sidebar')), { view: 'week1', layout: { beta: false } });
  assert.deepEqual(settings(previewUrl('https://example.org/', 'index.html', 'classic', 'top')), { view: 'classic', layout: { beta: false } });
});
