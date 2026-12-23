/**
 * Check that a finished row lists every file it wrote.
 *
 *   node scripts/ui/check-outputs.js
 *
 * One input can produce several outputs - a multi-page PDF becomes one image
 * per page - and the row has to show all of them, not just the first. The
 * converter reports them per input, so the row holds a list; the full path of
 * each stays in the tooltip while the row shows its basename.
 */
'use strict';

const { check, finish, instrumentFrontend, openPage } = require('./lib');

(async () => {
  const page = await openPage({ url: instrumentFrontend() });

  const settle = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  try {
    await page.evaluate(`
      (function(){
        var f = window.__flux;
        f.files.value.push({
          id: 'multi', name: 'report.pdf', size: 2048, type: 'application/pdf',
          path: 'C:/in/report.pdf', objectUrl: null, targetFormat: 'png',
          status: 'done', progress: 100,
          outputPaths: [
            'C:/out/report-page-1.png',
            'C:/out/report-page-2.png',
            'C:/out/report-page-3.png'
          ]
        });
        f.files.value.push({
          id: 'single', name: 'photo.png', size: 1024, type: 'image/png',
          path: 'C:/in/photo.png', objectUrl: null, targetFormat: 'jpg',
          status: 'done', progress: 100,
          outputPaths: ['C:/out/photo.jpg']
        });
        f.files.value.push({
          id: 'pending', name: 'notes.md', size: 512, type: 'text/markdown',
          path: 'C:/in/notes.md', objectUrl: null, targetFormat: 'html',
          status: 'ready', progress: 0
        });
        return true;
      })()
    `);
    await settle(500);

    const lists = await page.evaluate(`
      (function(){
        return Array.prototype.map.call(document.querySelectorAll('tbody tr'), function(row){
          return Array.prototype.map.call(
            row.querySelectorAll('.row-outputs li'),
            function(li){ return li.textContent.trim(); }
          );
        });
      })()
    `);

    check('a multi-output row lists every file it wrote',
      Array.isArray(lists[0]) && lists[0].length === 3, JSON.stringify(lists));

    check('the listed names are the basenames in page order',
      lists[0] && lists[0].join(',') ===
        'report-page-1.png,report-page-2.png,report-page-3.png',
      JSON.stringify(lists[0]));

    check('each output keeps its full path in the tooltip',
      await page.evaluate(
        "document.querySelector('.row-outputs li').title"
      ) === 'C:/out/report-page-1.png',
      'the tooltip lost the full path');

    check('a single-output row lists its one file',
      lists[1] && lists[1].join(',') === 'photo.jpg', JSON.stringify(lists[1]));

    check('an unfinished row lists nothing',
      Array.isArray(lists[2]) && lists[2].length === 0, JSON.stringify(lists[2]));

    // The grouping itself: the converter reports one entry per input holding
    // that input's outputs, and the same input can appear twice in a batch
    // (the same file added twice). applyOutputs pairs entries to rows in
    // request order and keeps each row's whole list.
    await page.evaluate(`
      (function(){
        var f = window.__flux;
        f.files.value.splice(0, f.files.value.length);
        f.files.value.push({
          id: 'dup-a', name: 'report.pdf', size: 2048, type: 'application/pdf',
          path: 'C:/in/report.pdf', objectUrl: null, targetFormat: 'png',
          status: 'ready', progress: 0
        });
        f.files.value.push({
          id: 'dup-b', name: 'report.pdf', size: 2048, type: 'application/pdf',
          path: 'C:/in/report.pdf', objectUrl: null, targetFormat: 'png',
          status: 'ready', progress: 0
        });
        f.files.value.push({
          id: 'broken', name: 'broken.pdf', size: 10, type: 'application/pdf',
          path: 'C:/in/broken.pdf', objectUrl: null, targetFormat: 'png',
          status: 'ready', progress: 0
        });
        f.applyOutputs(f.files.value, {
          status: 'complete',
          error: 'broken.pdf: not a pdf',
          outputs: [
            { input: 'C:/in/report.pdf', outputs: ['C:/out/report-page-1.png', 'C:/out/report-page-2.png'] },
            { input: 'C:/in/report.pdf', outputs: ['C:/out/report-page-1-1.png'] }
          ]
        });
        return true;
      })()
    `);
    await settle(400);

    const lists2 = await page.evaluate(`
      (function(){
        return Array.prototype.map.call(document.querySelectorAll('tbody tr'), function(row){
          return Array.prototype.map.call(
            row.querySelectorAll('.row-outputs li'),
            function(li){ return li.textContent.trim(); }
          );
        });
      })()
    `);

    check('the first duplicate row keeps its whole output list',
      lists2[0] && lists2[0].join(',') === 'report-page-1.png,report-page-2.png',
      JSON.stringify(lists2[0]));

    check('the second duplicate row gets the second entry, not the first',
      lists2[1] && lists2[1].join(',') === 'report-page-1-1.png',
      JSON.stringify(lists2[1]));

    check('a row with no entry in the result is marked failed and lists nothing',
      lists2[2] && lists2[2].length === 0
        && await page.evaluate("window.__flux.files.value[2].status") === 'error',
      JSON.stringify(lists2[2]));
  } finally {
    page.close();
  }

  finish();
})().catch((error) => {
  console.error('FAILED', error);
  process.exit(1);
});
