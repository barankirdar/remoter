import { access, mkdtemp, readFile, rm } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { setTimeout as delay } from 'node:timers/promises';

export function localPreview(value) {
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol) ||
      !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname) ||
      url.username || url.password) {
    throw new Error('Önizleme adresi ev bilgisayarındaki bir localhost HTTP(S) adresi olmalı.');
  }
  return url;
}

export async function capturePreview(url, destination, run, signal) {
  const response = await fetch(url, {
    method: 'HEAD',
    redirect: 'error',
    signal: AbortSignal.any([AbortSignal.timeout(5000), ...(signal ? [signal] : [])]),
  });
  if (!response.ok && response.status !== 405) {
    throw new Error(`Önizleme HTTP ${response.status} döndürdü.`);
  }
  const candidates = [process.env['ProgramFiles(x86)'], process.env.ProgramFiles, process.env.LOCALAPPDATA]
    .filter(Boolean)
    .map(root => join(root, 'Microsoft', 'Edge', 'Application', 'msedge.exe'));
  let edge;
  for (const candidate of candidates) {
    if (await access(candidate).then(() => true, () => false)) {
      edge = candidate;
      break;
    }
  }
  if (!edge) throw new Error('Microsoft Edge bulunamadı.');
  const profilePrefix = join(resolve(tmpdir()), 'remoter-edge-');
  const profile = await mkdtemp(profilePrefix);
  try {
    const captureSignal = AbortSignal.any([AbortSignal.timeout(20000), ...(signal ? [signal] : [])]);
    await run(edge, ['--headless', '--disable-gpu', '--no-first-run',
      `--user-data-dir=${profile}`, '--window-size=1440,900',
      `--screenshot=${destination}`, url.href], undefined, captureSignal);
    // Edge can return from its launcher before the browser has finished writing.
    while (true) {
      captureSignal.throwIfAborted();
      const png = await readFile(destination).catch(error => {
        if (error.code !== 'ENOENT' && error.code !== 'EBUSY') throw error;
      });
      if (png?.length >= 45 && png.subarray(0, 8).toString('hex') === '89504e470d0a1a0a' &&
          png.subarray(-8, -4).toString() === 'IEND') break;
      await delay(100, undefined, { signal: captureSignal });
    }
  } finally {
    if (profile.startsWith(profilePrefix) && profile.length > profilePrefix.length) {
      await rm(profile, { recursive: true, force: true, maxRetries: 2 }).catch(() => {});
    }
  }
}
