/* Isolated browser QA. Does not access or change the user's Chrome profile. */
const assert = require('node:assert/strict');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const manifest = require('../extension/manifest.json');
let playwright;
try { playwright = require(process.env.YT_LOCAL_PLAYWRIGHT || 'playwright'); }
catch (error) {
  if (process.env.YT_LOCAL_PLAYWRIGHT) throw error;
  playwright = require(path.join(process.env.LOCALAPPDATA || '', 'ms-playwright-go', '1.57.0', 'package'));
}
const { chromium } = playwright;
const root = path.resolve(__dirname, '..');
const appUrl = pathToFileURL(path.join(root, 'extension', 'app.html')).href;

function mockChrome() {
  const defaults = {
    mode: 'video', resolution: 'best', container: 'auto', codec: 'best', audio_format: 'mp3',
    audio_quality: '0', subtitles: false, subtitle_langs: 'it,en', thumbnail: false,
    metadata: true, playlist: false, playlist_limit: 50, cookie_source: 'none', cookie_file: '',
    download_dir: 'C:\\Users\\Demo\\Downloads\\Social Download'
  };
  const qa = window.__qa = {
    requests: [], settings: defaults, next: 1, failHello: false, nativeVersion: '1.4.1', galleryAvailable: true, analyzeTitle: 'Big Buck Bunny — Blender Foundation | 4K', accessNote: '',
    cookieFilePath: 'C:\\Test cookies\\session.txt', cookieFileError: '',
    deferAnalysis: false, heldAnalyses: [],
    replyToAnalysis(index, error = '') {
      const request = qa.heldAnalyses[index];
      qa.dispatch(error
        ? { id: request.id, ok: false, error }
        : { id: request.id, ok: true, result: { title: `Analysis ${index}`, duration: 60, heights: [1080], formats: [], thumbnail: '' } });
    },
    jobs: [
      { id: 'complete', url: 'https://www.youtube.com/watch?v=BaW_jenozKc', title: 'Video project · Original audio', status: 'completed', progress: 100, created_at: 1, file_count: 8, files: ['last1.mp3', 'last2.mp3'], options: { mode: 'audio', audio_format: 'mp3', audio_quality: '320' } }
    ],
    dispatch(value) { for (const callback of qa.listeners) callback(value); },
    listeners: [], disconnected: []
  };
  window.chrome = {
    runtime: {
      connect() {
        return {
          onMessage: { addListener(callback) { qa.listeners.push(callback); } },
          onDisconnect: { addListener(callback) { qa.disconnected.push(callback); } },
          postMessage(request) {
            qa.requests.push(request);
            if (request.action === 'analyze' && qa.deferAnalysis) {
              qa.heldAnalyses.push(request);
              return;
            }
            setTimeout(() => {
              let result;
              if (request.action === 'hello') {
                if (qa.failHello) { qa.dispatch({ id: request.id, ok: false, error: 'The local helper is missing. Run install.cmd, then click Retry.' }); return; }
                result = { version: qa.nativeVersion, settings: qa.settings, jobs: qa.jobs, download_dir: qa.settings.download_dir,
                  ytdlp: { available: true, version: '2026.11.03' }, gallerydl: { available: qa.galleryAvailable, version: '1.30.10' }, ffmpeg: { available: true, version: '8.0.1' }, node: { available: true, version: 'v24.10.0' } };
              } else if (request.action === 'analyze') {
                result = request.payload.mode === 'post'
                  ? { title: 'Example post', media_count: 3, duration: null, heights: [], formats: [], thumbnail: '', access_note: qa.accessNote }
                  : { id: 'sample', title: qa.analyzeTitle, uploader: 'Blender Foundation', duration: 596, heights: [2160, 1440, 1080, 720, 480, 360], formats: Array.from({ length: 28 }, (_, i) => ({ format_id: String(i) })), thumbnail: '' };
              }
              else if (request.action === 'enqueue') {
                result = { id: `queued-${qa.next++}`, url: request.payload.url, title: qa.analyzeTitle, status: 'running', progress: 42.7, speed: '12.4 MiB/s', eta: '18 s', detail: 'Downloading…', created_at: Date.now(), options: request.payload, files: [] };
                if (request.payload.mode === 'post') Object.assign(result, { title: 'Example post', progress: 0, speed: '', eta: '', detail: '2 files saved…', file_count: 2, access_note: qa.accessNote });
                qa.jobs.push(result);
              } else if (request.action === 'cancel_analysis') result = { cancelled: true };
              else if (request.action === 'settings') { qa.settings = { ...qa.settings, ...request.payload.settings }; result = qa.settings; }
              else if (request.action === 'list') result = { jobs: qa.jobs, settings: qa.settings };
              else if (request.action === 'choose_folder') result = { path: 'D:\\Video\\YouTube' };
              else if (request.action === 'choose_cookie_file') {
                if (qa.cookieFileError) { qa.dispatch({ id: request.id, ok: false, error: qa.cookieFileError }); return; }
                result = { path: qa.cookieFilePath };
              }
              else if (request.action === 'open_folder') result = { opened: true };
              else if (request.action === 'cancel') {
                result = qa.jobs.find(job => job.id === request.payload.job_id);
                result.status = 'cancelled'; result.detail = 'Canceled. Partial files are still available.';
              } else if (request.action === 'source') result = { url: 'https://www.youtube.com/watch?v=BaW_jenozKc' };
              qa.dispatch({ id: request.id, ok: true, result });
            }, 12);
          }
        };
      }
    }
  };
}

let browser;
async function main() {
  browser = await chromium.launch({ executablePath: process.env.YT_LOCAL_CHROME || path.join(process.env.ProgramFiles || 'C:/Program Files', 'Google', 'Chrome', 'Application', 'chrome.exe'), headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1200 }, deviceScaleFactor: 1 });
  await context.addInitScript(mockChrome);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(appUrl);
  await page.locator('#connection.ready').waitFor();
  assert.equal(await page.locator('html').getAttribute('lang'), 'en');
  assert.equal(await page.title(), 'Social Download · Download');
  assert.match(await page.locator('.heading p').textContent(), /Vimeo, Reddit, X, YouTube, Instagram and TikTok/);
  assert.equal(await page.locator('.tools-heading > span').textContent(), `Social Download · v${manifest.version}`);
  assert.equal(await page.locator('#ytdlp-version').textContent(), '2026.11.03');
  assert.equal(await page.locator('.job-detail').last().textContent(), '8 files saved');
  await page.locator('#use-tab').click();
  await page.waitForFunction(() => document.getElementById('url').value.includes('BaW_jenozKc'));
  assert.match(await page.locator('#url').inputValue(), /BaW_jenozKc/);
  await page.locator('#analyze').click();
  await page.locator('#preview:not([hidden])').waitFor();
  assert.match(await page.locator('#video-formats').textContent(), /28 formats.*2160p/);
  assert.equal(await page.locator('.sidebar, .right-column, [data-preset], #save-settings').count(), 0, 'single calm flow without competing navigation/actions');
  assert.equal(await page.locator('.engine-details').getAttribute('open'), null);
  const flow = await page.evaluate(() => ['source-heading', 'format-heading', 'clip-heading', 'folder-heading', 'access-heading', 'download-button'].map(id => document.getElementById(id).getBoundingClientRect().top));
  assert.ok(flow.every((position, index) => index === 0 || position > flow[index-1]), 'link -> format -> clip -> folder -> access -> CTA');
  await page.locator('#resolution').selectOption('2160');
  await page.locator('#container').selectOption('mkv');
  await page.locator('#trim-start').fill('00:01:30,500');
  await page.locator('#trim-end').fill('02:00.750');
  assert.match(await page.locator('#trim-hint').textContent(), /01:30.5 → 02:00.75.*duration 00:30.25/);
  assert.match(await page.locator('#trim-hint').textContent(), /re-encoded/);
  await page.locator('#download-button').click();
  await page.locator('.job.running').waitFor();
  assert.match(await page.locator('.job-progress-text').textContent(), /42.7%.*12.4 MiB\/s/);
  assert.equal(await page.locator('#queue-count').textContent(), '1');
  assert.equal(await page.locator('.job.running .clip-tag').textContent(), '01:30.5 → 02:00.75');
  await page.waitForFunction(() => window.__qa.requests.some(request => request.action === 'settings'));
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'settings').some(request => 'clip_start' in request.payload.settings || 'clip_end' in request.payload.settings)), false, 'clip range never persists in settings');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'desktop overflows horizontally');
  await page.locator('#toast').evaluate(node => { node.hidden = true; });
  await page.screenshot({ path: path.join(root, '.qa-ui-desktop-v1.4.png'), fullPage: true });
  await page.locator('.job.running .job-actions button').click();
  await page.locator('.job.cancelled').waitFor();
  assert.equal(await page.locator('#queue-count').textContent(), '0');
  await page.locator('#clear-trim').click();
  assert.equal(await page.locator('#trim-start').inputValue(), '');
  assert.equal(await page.locator('#trim-end').inputValue(), '');
  assert.match(await page.locator('#trim-hint').textContent(), /full video/);
  // Bad syntax, ordering and a start past the known source duration stop at inline validation.
  const enqueueCount = await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'enqueue').length);
  for (const [start, end] of [['abc', '90'], ['-1', '90'], ['1:60', '90'], ['00:60:00', ''], ['1.1234', ''], ['30', '30'], ['', '0'], ['596', '']]) {
    await page.locator('#trim-start').fill(start);
    await page.locator('#trim-end').fill(end);
    assert.equal(await page.locator('#trim-error').isVisible(), true, `invalid clip ${start} -> ${end}`);
    assert.equal(await page.locator('#download-button').isDisabled(), true);
  }
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'enqueue').length), enqueueCount);
  await page.locator('#trim-start').fill('590');
  await page.locator('#trim-end').fill('700');
  assert.equal(await page.locator('#download-button').isDisabled(), false, 'end past duration clamps at actual video end');
  assert.match(await page.locator('#trim-hint').textContent(), /duration 00:06/);
  await page.locator('#clear-trim').click();
  await page.locator('#trim-end').fill('30');
  assert.match(await page.locator('#trim-hint').textContent(), /00:00 → 00:30/);
  await page.locator('#clear-trim').click();
  await page.locator('#trim-start').fill('01:30');
  assert.match(await page.locator('#trim-hint').textContent(), /01:30 → 09:56.*duration 08:26/);
  // Old Native Messaging processes can survive a page refresh. Never silently download a whole file.
  await page.evaluate(() => { window.__qa.nativeVersion = '1.0.0'; });
  await page.locator('#connection').click();
  await page.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  await page.locator('#download-button').click();
  assert.match(await page.locator('#alert-text').textContent(), /chrome:\/\/extensions.*video clips/);
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'enqueue').length), enqueueCount, 'old host cannot receive clip enqueue');
  await page.evaluate(() => { window.__qa.nativeVersion = '1.2.0'; });
  await page.locator('#connection').click();
  await page.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  // Initial source replay and re-analyzing preserve a range; a new source clears it.
  await page.evaluate(() => window.__qa.dispatch({ event: 'source', initial: true, data: { url: document.getElementById('url').value } }));
  assert.equal(await page.locator('#trim-start').inputValue(), '01:30');
  await page.locator('#analyze').click();
  await page.waitForFunction(() => !document.getElementById('analyze').disabled);
  assert.equal(await page.locator('#trim-start').inputValue(), '01:30');
  await page.evaluate(() => window.__qa.dispatch({ event: 'source', data: { url: 'https://www.youtube.com/watch?v=NEWVIDEO123' } }));
  assert.equal(await page.locator('#trim-start').inputValue(), '');
  assert.equal(await page.locator('#trim-end').inputValue(), '');
  await page.locator('#audio-mode').click();
  assert.equal(await page.locator('#audio-options').isVisible(), true);
  assert.equal(await page.locator('#video-options').isVisible(), false);
  await page.locator('#audio-quality').selectOption('320');
  await page.locator('#audio-format').selectOption('opus');
  assert.equal(await page.locator('#audio-quality').inputValue(), '256');
  assert.equal(await page.locator('#audio-quality option[value="320"]').evaluate(option => option.disabled), true);
  await page.locator('#audio-format').selectOption('flac');
  assert.equal(await page.locator('#audio-quality').isDisabled(), true);
  await page.locator('#audio-format').selectOption('mp3');
  await page.locator('#cookie-source').selectOption('file');
  assert.equal(await page.locator('#cookie-file-label').isVisible(), true);
  await page.locator('#download-button').click();
  assert.match(await page.locator('#alert-text').textContent(), /cookies.txt.*full path/);
  await page.locator('#choose-cookie-file').click();
  await page.waitForFunction(() => document.getElementById('cookie-file').value === window.__qa.cookieFilePath);
  const selectedCookieFile = await page.locator('#cookie-file').inputValue();
  await page.evaluate(() => { window.__qa.cookieFilePath = ''; });
  await page.locator('#choose-cookie-file').click();
  await page.waitForFunction(() => !document.getElementById('choose-cookie-file').disabled);
  assert.equal(await page.locator('#cookie-file').inputValue(), selectedCookieFile);
  await page.evaluate(() => { window.__qa.cookieFileError = 'Choose a cookie file in Netscape format.'; });
  await page.locator('#choose-cookie-file').click();
  await page.locator('#cookie-file-error:not([hidden])').waitFor();
  assert.match(await page.locator('#cookie-file-error').textContent(), /Netscape/);
  assert.equal(await page.locator('#cookie-file').inputValue(), selectedCookieFile);
  await page.locator('#analyze').click();
  await page.waitForFunction(() => !document.getElementById('analyze').disabled);
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'analyze').at(-1).payload.cookie_file), selectedCookieFile);
  await page.locator('#choose-folder').click();
  await page.waitForFunction(() => document.getElementById('download-dir').value.startsWith('D:'));
  assert.match(await page.locator('#destination').textContent(), /YouTube/);
  await page.locator('#cookie-source').selectOption('none');
  await page.locator('#trim-end').fill('45,250');
  assert.match(await page.locator('#trim-hint').textContent(), /00:00 → 00:45.25/);
  assert.match(await page.locator('#trim-hint').textContent(), /re-encoded/);
  await page.locator('#audio-format').selectOption('best');
  assert.match(await page.locator('#format-hint').textContent(), /re-encoding/);
  assert.equal(await page.locator('#audio-format option[value="best"]').textContent(), 'Original format');
  await page.locator('#audio-format').selectOption('mp3');
  await page.locator('#download-button').click();
  await page.waitForFunction(() => window.__qa.requests.filter(request => request.action === 'enqueue').length === 2);
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'enqueue').at(-1).payload.mode), 'audio');
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'enqueue').at(-1).payload.clip_start), '');
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'enqueue').at(-1).payload.clip_end), '45,250');
  await page.waitForFunction(() => window.__qa.settings.download_dir.startsWith('D:'));
  assert.equal(await page.evaluate(() => 'clip_start' in window.__qa.settings || 'clip_end' in window.__qa.settings), false);
  await page.locator('#open-folder').click();
  await page.waitForFunction(() => window.__qa.requests.some(request => request.action === 'open_folder'));
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(request => request.action === 'open_folder').at(-1).payload.download_dir), await page.locator('#download-dir').inputValue());
  await page.evaluate(() => { window.__qa.analyzeTitle = '<img src=x onerror="window.__XSS=true"> Evil <script>window.__XSS=true</script>'; });
  await page.locator('#analyze').click();
  await page.waitForFunction(() => document.getElementById('video-title').textContent.startsWith('<img'));
  assert.equal(await page.evaluate(() => !!window.__XSS), false);
  assert.equal(await page.locator('#video-title img, #video-title script').count(), 0);
  await page.locator('#url').fill('https://youtube.com.evil.test/watch?v=123');
  assert.equal(await page.locator('#trim-end').inputValue(), '', 'manual URL changes clear the range');
  await page.locator('#download-button').click();
  assert.match(await page.locator('#alert-text').textContent(), /link.*supported site/);
  await page.evaluate(() => { window.__qa.failHello = true; });
  await page.locator('#connection').click();
  await page.locator('#connection.offline').waitFor();
  assert.match(await page.locator('#alert-text').textContent(), /install.cmd/);
  await page.evaluate(() => { window.__qa.failHello = false; });
  await page.locator('#retry').click();
  await page.locator('#connection.ready').waitFor();
  assert.equal(await page.locator('#alert').isVisible(), false);
  // A fresh mobile page checks initial layout and the same real controls.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await page.locator('#connection.ready').waitFor();
  await page.locator('#use-tab').click();
  await page.waitForFunction(() => document.getElementById('url').value.includes('BaW_jenozKc'));
  await page.locator('#analyze').click();
  await page.locator('#preview:not([hidden])').waitFor();
  await page.locator('#audio-mode').click();
  await page.locator('#trim-start').fill('15');
  await page.locator('#trim-end').fill('45');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'mobile overflows horizontally');
  for (const id of ['url', 'analyze', 'audio-format', 'trim-start', 'trim-end', 'download-button', 'choose-folder']) {
    const box = await page.locator('#'+id).boundingBox();
    assert.ok(box && box.x >= 0 && box.x + box.width <= 391, `${id} is outside mobile viewport`);
  }
  await page.locator('#toast').evaluate(node => { node.hidden = true; });
  await page.screenshot({ path: path.join(root, '.qa-ui-mobile-v1.4.png'), fullPage: true });
  await page.locator('.advanced summary').click();
  await page.locator('#playlist').check();
  assert.match(await page.locator('#trim-hint').textContent(), /every video in the playlist/);

  // Instagram posts keep the original media. A Reel and TikTok video keep conversion choices.
  const instagramPost = 'https://www.instagram.com/p/ABC_def-12/';
  await page.locator('#url').fill(instagramPost);
  assert.equal(await page.locator('#post-mode').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('#video-mode').isVisible(), true);
  assert.equal(await page.locator('#audio-mode').isVisible(), true);
  assert.equal(await page.locator('#video-options').isVisible(), false);
  assert.equal(await page.locator('#audio-options').isVisible(), false);
  assert.equal(await page.locator('.advanced').isVisible(), false);
  assert.equal(await page.locator('.clip-section').isVisible(), false);
  assert.equal(await page.locator('#trim-start').inputValue(), '');
  assert.equal(await page.locator('#access-heading').textContent(), 'Instagram access');
  await page.locator('#cookie-source').selectOption('firefox');
  assert.match(await page.locator('#cookie-hint').textContent(), /Firefox.*Instagram/);
  await page.evaluate(() => { window.__qa.accessNote = 'The file has no active Instagram session. Trying as public content.'; });
  await page.locator('#analyze').click();
  await page.locator('#preview:not([hidden])').waitFor();
  assert.equal(await page.locator('#video-formats').textContent(), '3 original files');
  assert.equal(await page.locator('#video-meta').textContent(), 'Instagram');
  assert.match(await page.locator('#analysis-access-note').textContent(), /active Instagram session.*public content/);
  assert.equal(await page.evaluate(() => window.__qa.requests.filter(r => r.action === 'analyze').at(-1).payload.mode), 'post');
  await page.locator('#download-button').click();
  await page.locator('.job.running .indeterminate').waitFor();
  assert.equal(await page.locator('.job.running .indeterminate').getAttribute('aria-valuenow'), null);
  assert.match(await page.locator('.job.running .job-tags').textContent(), /Instagram.*Original post/);
  assert.match(await page.locator('.job.running .job-detail').first().textContent(), /2 files saved/);
  assert.match(await page.locator('.job.running .job-access-note').textContent(), /public content/);
  const postRequest = await page.evaluate(() => window.__qa.requests.filter(r => r.action === 'enqueue').at(-1).payload);
  assert.equal(postRequest.mode, 'post');
  assert.equal(postRequest.playlist, false);
  assert.equal(postRequest.cookie_source, 'firefox');
  assert.equal('clip_start' in postRequest || 'resolution' in postRequest || 'container' in postRequest, false);
  await page.waitForFunction(() => window.__qa.settings.cookie_source === 'firefox');
  assert.equal(await page.evaluate(() => window.__qa.settings.mode), 'video');
  await page.setViewportSize({ width: 1440, height: 1200 });
  await page.locator('#toast').evaluate(node => { node.hidden = true; });
  await page.screenshot({ path: path.join(root, '.qa-ui-instagram-v1.4.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => {
    const qa = window.__qa;
    const job = qa.jobs.find(item => item.options.mode === 'post');
    Object.assign(job, { status: 'completed', progress: 100, file_count: 3, detail: job.access_note });
    qa.dispatch({ event: 'job', data: job });
  });
  assert.match(await page.locator('.job.completed .job-access-note').textContent(), /public content/);
  await page.evaluate(() => {
    const qa = window.__qa;
    const job = qa.jobs.find(item => item.options.mode === 'post');
    Object.assign(job, { status: 'failed', error: 'Instagram download failed.' });
    qa.dispatch({ event: 'job', data: job });
    qa.accessNote = '';
  });
  assert.equal(await page.locator('.job.failed .job-access-note').count(), 0);
  await page.locator('#video-mode').click();
  assert.equal(await page.locator('#preview').isVisible(), false);
  assert.equal(await page.locator('#analysis-access-note').isVisible(), false);
  assert.equal(await page.locator('.clip-section').isVisible(), true);
  assert.equal(await page.locator('#playlist').isVisible(), false);
  await page.locator('#trim-start').fill('5');
  await page.locator('#post-mode').click();
  assert.equal(await page.locator('#trim-start').inputValue(), '');

  await page.locator('#url').fill('https://instagram.com/someone/reels/AbC_de/');
  assert.equal(await page.locator('#video-mode').getAttribute('aria-pressed'), 'true');
  await page.locator('#url').fill('https://www.tiktok.com/@someone/video/12345');
  assert.equal(await page.locator('#video-mode').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('#access-heading').textContent(), 'TikTok access');
  await page.locator('#audio-mode').click();
  await page.locator('#trim-start').fill('1.5');
  await page.locator('#trim-end').fill('4');
  await page.locator('#download-button').click();
  await page.waitForFunction(() => window.__qa.requests.filter(r => r.action === 'enqueue').at(-1).payload.mode === 'audio');
  const tiktokAudio = await page.evaluate(() => window.__qa.requests.filter(r => r.action === 'enqueue').at(-1).payload);
  assert.equal(tiktokAudio.playlist, false, 'a remembered YouTube playlist does not affect TikTok');
  assert.equal(tiktokAudio.clip_start, '1.5');
  await page.waitForFunction(() => window.__qa.settings.mode === 'audio');
  await page.locator('#url').fill('https://vt.tiktok.com/AbCd_/');
  assert.equal(await page.locator('#post-mode').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('#video-mode').isVisible(), true);
  await page.locator('#url').fill('https://m.tiktok.com/@someone/photo/12345');
  assert.equal(await page.locator('#post-mode').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('#video-mode').isVisible(), false);
  assert.equal(await page.locator('#audio-mode').isVisible(), false);
  await page.locator('#analyze').click();
  await page.locator('#preview:not([hidden])').waitFor();
  await page.locator('#toast').evaluate(node => { node.hidden = true; });
  await page.screenshot({ path: path.join(root, '.qa-ui-tiktok-v1.4.png'), fullPage: true });
  await page.locator('#url').fill('https://www.instagram.com/share/reel/AbCd/');
  assert.equal(await page.locator('#post-mode').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('#video-mode').isVisible(), false);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'mobile post flow overflows horizontally');

  await page.evaluate(() => { window.__qa.nativeVersion = '1.1.0'; });
  await page.locator('#connection').click();
  await page.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  const oldHostRequests = await page.evaluate(() => window.__qa.requests.length);
  await page.locator('#analyze').click();
  assert.match(await page.locator('#alert-text').textContent(), /install\.cmd.*Instagram and TikTok/);
  await page.locator('#download-button').click();
  assert.equal(await page.evaluate(() => window.__qa.requests.length), oldHostRequests, 'older host gets no social request');
  await page.evaluate(() => { window.__qa.nativeVersion = '1.2.0'; window.__qa.galleryAvailable = false; });
  await page.locator('#connection').click();
  await page.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  await page.locator('#url').fill(instagramPost);
  await page.locator('#cookie-source').selectOption('none');
  await page.locator('#analyze').click();
  await page.locator('#preview:not([hidden])').waitFor();
  assert.equal(await page.locator('#video-formats').textContent(), '3 original files', 'public Instagram can use the native yt-dlp path without gallery-dl');
  await page.locator('#url').fill('https://www.instagram.com/someone/');
  await page.locator('#download-button').click();
  assert.match(await page.locator('#alert-text').textContent(), /link.*supported site/);
  await page.locator('#url').fill('https://www.youtube.com/watch?v=BaW_jenozKc');
  assert.equal(await page.locator('#post-mode').isVisible(), false);
  assert.equal(await page.locator('#audio-mode').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('.clip-section').isVisible(), true);

  // Video-only platforms keep the ordinary format and clip controls and never inherit YouTube playlist mode.
  const newPlatforms = [
    ['Vimeo', 'https://player.vimeo.com/video/123456?h=abcdef1234&autoplay=1'],
    ['Reddit', 'https://old.reddit.com/r/animals/comments/1abc2d/a_short_video/'],
    ['X', 'https://mobile.twitter.com/i/web/status/1234567890123456789/video/2'],
  ];
  await page.evaluate(() => { window.__qa.nativeVersion = '1.3.0'; });
  await page.locator('#connection').click();
  await page.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  for (const [site, link] of newPlatforms) {
    await page.locator('#url').fill(link);
    const before = await page.evaluate(() => window.__qa.requests.length);
    await page.locator('#analyze').click();
    assert.match(await page.locator('#alert-text').textContent(), new RegExp(`install\\.cmd.*${site}`));
    await page.locator('#download-button').click();
    assert.equal(await page.evaluate(() => window.__qa.requests.length), before);
  }
  await page.evaluate(() => { window.__qa.nativeVersion = '1.4.0'; });
  await page.locator('#connection').click();
  await page.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  for (const [site, link] of newPlatforms) {
    await page.locator('#url').fill(link);
    assert.equal(await page.locator('#video-mode').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('#audio-mode').isVisible(), true);
    assert.equal(await page.locator('#post-mode').isVisible(), false);
    assert.equal(await page.locator('.clip-section').isVisible(), true);
    assert.equal(await page.locator('#playlist').isVisible(), false);
    assert.equal(await page.locator('#access-heading').textContent(), `${site} access`);
    await page.locator('#analyze').click();
    await page.locator('#preview:not([hidden])').waitFor();
    assert.ok((await page.locator('#video-meta').textContent()).startsWith(site));
    assert.equal(await page.evaluate(() => window.__qa.requests.filter(r => r.action === 'analyze').at(-1).payload.url), link);
    await page.locator('#audio-mode').click();
    await page.locator('#trim-start').fill('1.5');
    await page.locator('#trim-end').fill('4');
    await page.locator('#download-button').click();
    await page.waitForFunction(link => window.__qa.requests.filter(r => r.action === 'enqueue').at(-1).payload.url === link, link);
    const payload = await page.evaluate(() => window.__qa.requests.filter(r => r.action === 'enqueue').at(-1).payload);
    assert.equal(payload.mode, 'audio');
    assert.equal(payload.playlist, false);
    assert.equal(payload.clip_start, '1.5');
    await page.waitForFunction(site => [...document.querySelectorAll('.job .source-tag')].some(tag => tag.textContent === site), site);
  }

  // Delayed fixtures exercise user actions while a cookie-enabled check is still running.
  const delayed = await context.newPage();
  delayed.on('pageerror', error => errors.push(error.message));
  await delayed.goto(appUrl);
  await delayed.locator('#connection.ready').waitFor();
  assert.match(await delayed.locator('#source-hint').textContent(), /Analyze is optional/);
  await delayed.locator('#url').fill('https://vimeo.com/13864570');
  await delayed.locator('#cookie-source').selectOption('file');
  await delayed.locator('#cookie-file').fill('C:\\Test cookies\\session.txt');
  await delayed.evaluate(() => { window.__qa.deferAnalysis = true; });
  await delayed.locator('#analyze').click();
  await delayed.waitForFunction(() => window.__qa.heldAnalyses.length === 1);
  await delayed.evaluate(() => document.getElementById('analyze').dispatchEvent(new Event('click')));
  assert.equal(await delayed.evaluate(() => window.__qa.heldAnalyses.length), 1, 'repeated Analyze cannot start a second check');
  const firstId = await delayed.evaluate(() => window.__qa.heldAnalyses[0].payload.analysis_id);
  assert.match(firstId, /^[0-9a-f]{32}$/);

  await delayed.locator('#cookie-source').selectOption('firefox');
  assert.equal(await delayed.locator('#analyze').isEnabled(), true);
  assert.equal(await delayed.evaluate(() => window.__qa.requests.filter(r => r.action === 'cancel_analysis').at(-1).payload.analysis_id), firstId);
  await delayed.locator('#analyze').click();
  await delayed.waitForFunction(() => window.__qa.heldAnalyses.length === 2);
  await delayed.evaluate(() => window.__qa.replyToAnalysis(0, 'Analysis cancelled.'));
  assert.equal(await delayed.locator('#analyze').isDisabled(), true, 'an old finally must not unlock a newer Analyze');
  assert.equal(await delayed.locator('#alert').isVisible(), false);

  await delayed.locator('#url').fill('https://vimeo.com/148751763');
  assert.equal(await delayed.locator('#analyze').isEnabled(), true);
  await delayed.locator('#analyze').click();
  await delayed.waitForFunction(() => window.__qa.heldAnalyses.length === 3);
  await delayed.evaluate(() => window.__qa.replyToAnalysis(1));
  assert.equal(await delayed.locator('#preview').isVisible(), false, 'late results for old access settings stay hidden');
  assert.equal(await delayed.locator('#analyze').isDisabled(), true);

  await delayed.locator('.advanced summary').click();
  await delayed.locator('#container').selectOption('webm');
  await delayed.locator('#codec').selectOption('h264');
  const cancelsBeforeInvalidDownload = await delayed.evaluate(() => window.__qa.requests.filter(r => r.action === 'cancel_analysis').length);
  await delayed.locator('#download-button').click();
  assert.equal(await delayed.evaluate(() => window.__qa.requests.filter(r => r.action === 'cancel_analysis').length), cancelsBeforeInvalidDownload, 'invalid downloads do not cancel a useful check');
  await delayed.locator('#container').selectOption('mp4');
  await delayed.locator('#download-button').click();
  await delayed.waitForFunction(() => window.__qa.requests.some(r => r.action === 'enqueue'));
  await delayed.waitForFunction(() => !document.getElementById('download-button').disabled);
  const startActions = await delayed.evaluate(() => window.__qa.requests.map(r => r.action));
  assert.equal(startActions[startActions.indexOf('enqueue') - 1], 'cancel_analysis', 'a valid download cancels Analyze before enqueue');
  assert.equal(await delayed.locator('#analyze').isEnabled(), true);
  await delayed.evaluate(() => window.__qa.replyToAnalysis(2, 'Analysis cancelled.'));
  assert.equal(await delayed.locator('#alert').isVisible(), false);

  await delayed.locator('#url').fill('https://www.instagram.com/reel/ExamplePost/');
  await delayed.locator('#analyze').click();
  await delayed.waitForFunction(() => window.__qa.heldAnalyses.length === 4);
  await delayed.locator('#post-mode').click();
  assert.equal(await delayed.locator('#analyze').isEnabled(), true, 'switching to Original post cancels the video check');
  await delayed.evaluate(() => window.__qa.replyToAnalysis(3, 'Analysis cancelled.'));

  await delayed.locator('#cookie-source').selectOption('file');
  await delayed.locator('#analyze').click();
  await delayed.waitForFunction(() => window.__qa.heldAnalyses.length === 5);
  await delayed.locator('#cookie-file').fill('C:\\Test cookies\\fresh-session.txt');
  assert.equal(await delayed.locator('#analyze').isEnabled(), true, 'changing the cookie file cancels the old check');
  await delayed.evaluate(() => window.__qa.replyToAnalysis(4, 'Analysis cancelled.'));

  // A pre-optimization native host keeps one check in flight and gets no unsupported cancel action.
  await delayed.evaluate(() => { window.__qa.nativeVersion = '1.4.0'; });
  await delayed.locator('#connection').click();
  await delayed.waitForFunction(() => document.querySelector('#connection span').textContent === 'Ready');
  await delayed.locator('#analyze').click();
  await delayed.waitForFunction(() => window.__qa.heldAnalyses.length === 6);
  const oldHostCancelCount = await delayed.evaluate(() => window.__qa.requests.filter(r => r.action === 'cancel_analysis').length);
  await delayed.locator('#cookie-source').selectOption('none');
  assert.equal(await delayed.locator('#analyze').isDisabled(), true);
  assert.equal(await delayed.evaluate(() => window.__qa.requests.filter(r => r.action === 'cancel_analysis').length), oldHostCancelCount);
  await delayed.evaluate(() => window.__qa.replyToAnalysis(5));
  assert.equal(await delayed.locator('#analyze').isEnabled(), true);
  assert.equal(await delayed.locator('#preview').isVisible(), false);

  await delayed.evaluate(() => {
    window.__qa.dispatch({ event: 'job', data: {
      id: 'preparing', title: 'Sample video', platform: 'vimeo', status: 'running', progress: 0,
      speed: '', detail: 'Preparing account access…', created_at: Date.now() + 100,
      options: { mode: 'video', resolution: '1080', container: 'mp4' }
    } });
  });
  const preparing = delayed.locator('.job').filter({ hasText: 'Sample video' });
  assert.equal(await preparing.locator('.progress-track').getAttribute('aria-valuenow'), null);
  assert.match(await preparing.textContent(), /Preparing account access/);
  assert.doesNotMatch(await preparing.textContent(), /0\.0%/);
  await delayed.close();
  assert.deepEqual(errors, [], 'page script errors');
  console.log('PASS UI: existing platform and clip flows; cookie-aware analysis cancellation, stale reply isolation, direct download, old-host compatibility and preparation feedback.');
  await browser.close();
}
main().catch(error => { console.error(error); process.exitCode = 1; }).finally(async () => { if (browser) await browser.close(); });
