import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, readFile, rename, unlink } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { capturePreview, localPreview } from './preview.mjs';

const project = resolve(process.argv[2]);
const results = join(project, 'products', 'goals');
const cancel = new AbortController();
process.stdin.once('data', () => cancel.abort());
process.stdin.once('end', () => cancel.abort());

function plan(goal) {
  const lines = goal.trim().split(/\r?\n/).filter(line => line.trim());
  if (lines.length > 5) throw new Error('Enter up to five screenshot requests, one per line.');
  return lines.map(line => {
    const preview = /^(?:please )?(?:take|save|capture) (?:a )?screenshot (?:of|at) (https?:\/\/\S+)\s*$/i.exec(line.trim());
    if (preview) return { label: preview[1], url: localPreview(preview[1]) };
    if (/^(?:please )?(?:take|save|capture) (?:a )?screenshot of (?:the )?project folder[.!]?$/i.test(line.trim())) {
      return { label: 'Project folder in File Explorer' };
    }
    throw new Error('Unsupported request: ' + line + '. Remaining: the entire goal. Use a manual workflow for other actions.');
  });
}

function run(executable, args, input, signal) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, { cwd: project, windowsHide: true, signal, stdio: 'ignore' });
    let failure;
    child.once('error', error => { failure = error; });
    child.once('close', code => {
      if (failure || code !== 0) reject(failure || new Error('Capture exited with code ' + code));
      else resolve();
    });
  });
}

async function execute() {
  const steps = plan(process.env.REMOTER_GOAL || '');
  console.log('Plan: ' + steps.map(step => 'capture and verify ' + step.label).join('; '));
  await mkdir(results, { recursive: true });
  const folder = await mkdtemp(join(results, 'run-'));
  const remaining = [];
  let completed = 0;
  for (const [index, step] of steps.entries()) {
    const path = join(folder, 'screenshot-' + (index + 1) + '.png');
    let saved = false;
    for (let attempt = 1; attempt <= 3 && !cancel.signal.aborted; attempt++) {
      const staging = path + '.' + attempt + '.png';
      console.log(step.label + ' — attempt ' + attempt + '/3');
      try {
        if (step.url) {
          await capturePreview(step.url, staging, run, cancel.signal);
        } else {
          const errorPath = staging + '.txt';
          await run(process.env.REMOTER_GUI_EXE, ['--capture-explorer', project, staging, errorPath],
            undefined, AbortSignal.any([cancel.signal, AbortSignal.timeout(25000)])).catch(async error => {
            throw new Error(await readFile(errorPath, 'utf8').catch(() => error.message));
          });
        }
        const png = await readFile(staging);
        if (png.length < 45 || png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a' ||
            png.subarray(-8, -4).toString() !== 'IEND') throw new Error('Capture did not produce a complete PNG.');
        cancel.signal.throwIfAborted();
        await rename(staging, path);
        console.log('Saved ' + path);
        completed++;
        saved = true;
        break;
      } catch (error) {
        if (cancel.signal.aborted) break;
        console.log('Capture failed: ' + error.message + (error.cause ? ' (' + error.cause.message + ')' : ''));
      } finally {
        await Promise.all([staging, staging + '.txt'].map(file => unlink(file).catch(() => {})));
      }
      if (attempt < 3 && !cancel.signal.aborted) {
        await delay(1000, undefined, { signal: cancel.signal }).catch(() => {});
      }
    }
    if (!saved) remaining.push(step.label);
  }
  console.log((cancel.signal.aborted ? 'Cancelled. ' : '') + 'Completed ' + completed + '/' + steps.length +
    '. Remaining: ' + (remaining.join('; ') || 'none'));
  return remaining.length ? 1 : 0;
}

try {
  process.exitCode = await execute();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
} finally {
  process.stdin.pause();
  process.stdin.destroy();
}
