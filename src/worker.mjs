import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { access, mkdir, readFile, readdir, realpath, stat, rename, appendFile, writeFile } from 'node:fs/promises';
import { resolve, join } from 'node:path';
import { capturePreview, localPreview } from './preview.mjs';
import { setTimeout as delay } from 'node:timers/promises';
import { createInterface } from 'node:readline';
import { runCodexSession } from './codex-session.mjs';

const [projectArg, queueArg, mode, mailJob] = process.argv.slice(2);
const jobName = /^[a-z0-9][a-z0-9_-]{0,63}\.json$/;
if (!projectArg || !queueArg || (mode && !['--watch', '--mail'].includes(mode)) ||
    (mode === '--mail' && !jobName.test(mailJob || ''))) {
  console.error('Kullanım: node worker.mjs <proje> <kuyruk> [--watch]');
  process.exit(2);
}

const project = resolve(projectArg);
const queue = resolve(queueArg);
const inbox = join(queue, 'inbox');
const processing = join(queue, 'processing');
const legacyOutbox = join(queue, 'outbox');
await Promise.all([inbox, processing].map(path => mkdir(path, { recursive: true })));
const queueId = createHash('sha256').update(await realpath(queue)).digest('hex').slice(0, 16);
const outbox = join(project, 'products', mode === '--mail' ? 'mail' : 'queue', queueId);
const approvalInput = mode === '--mail' ? createInterface({ input: process.stdin }) : null;
const decisions = approvalInput?.[Symbol.asyncIterator]();

async function askByMail(request) {
  process.stdout.write(JSON.stringify({ approval: request }) + '\n');
  const line = await decisions.next();
  return line.done ? 'decline' : JSON.parse(line.value).decision;
}

await access(project);
await mkdir(outbox, { recursive: true });

function run(executable, args, input, signal) {
  return new Promise((resolve, reject) => {
    const child = spawn(executable, args, {
      cwd: project,
      windowsHide: true,
      signal,
      stdio: ['pipe', mode === '--mail' ? 'ignore' : 'inherit', 'inherit'],
    });
    child.once('error', reject);
    child.stdin.on('error', reject);
    child.once('close', code => {
      if (code === 0) resolve();
      else reject(new Error(`${executable} çıkış kodu: ${code}`));
    });
    child.stdin.end(input, 'utf8');
  });
}

async function processJob(name) {
  const claimed = join(processing, name);
  const legacy = join(legacyOutbox, name.slice(0, -5));
  const processed = await stat(legacy).then(() => true, error => {
    if (error.code === 'ENOENT') return false;
    throw error;
  });
  if (processed) return;
  // A directory reserves the task ID before Codex can modify the project.
  const result = join(outbox, name.slice(0, -5));
  try {
    await mkdir(result);
  } catch (error) {
    if (error.code === 'EEXIST') return;
    throw error;
  }

  await rename(join(inbox, name), claimed);
  let status;
  try {
    const job = JSON.parse((await readFile(claimed, 'utf8')).replace(/^\uFEFF/, ''));
    const explorer = job?.screenshotExplorer === true;
    const attachments = Array.isArray(job?.attachments) ? job.attachments : [];
    if (typeof job?.prompt !== 'string' || (!job.prompt.trim() && !explorer && !attachments.length && job.screenshotUrl === undefined) ||
        job.prompt.length > 20000 ||
        (job.screenshot !== undefined && typeof job.screenshot !== 'boolean')) {
      throw new Error('Görev, 1–20000 karakterlik prompt ve isteğe bağlı boolean screenshot içermeli.');
    }
    const preview = job.screenshotUrl === undefined ? null : localPreview(job.screenshotUrl);
    if (preview && explorer) throw new Error('Bir görevde Gezgin ve web önizlemesinden birini seç.');
    const reply = join(result, 'response.txt');
    const pngPath = join(result, 'screenshot.png');
    const args = ['-a', 'never', 'exec', '--sandbox', 'workspace-write',
      '--add-dir', result, '--output-last-message', reply, '-'];
    let prompt = job.prompt;
    if (prompt.trim()) {
      prompt += `\n\nSave generated deliverables for this job in ${result}. Apply requested project changes in the project itself.`;
    }
    if (prompt.trim() && attachments.length) {
      prompt += `\n\nRequested email attachments: ${JSON.stringify(attachments)}. Paths under output/ refer to ${result}. Use that folder for generated output files requested there.`;
    }
    if (preview && prompt.trim()) {
      prompt += `\n\nBu görevden sonra işçi ${preview.href} yerel önizlemesinin ekran görüntüsünü alacak. Projenin normal önizleme sunucusu gerekiyorsa bu adreste hazır bırak.`;
    } else if (job.screenshot && !explorer && !preview) {
      prompt += `\n\nİstenen uygulama görünümünü tarayıcıda açabiliyorsan gerçek bir ekran görüntüsü al ve PNG olarak şu konuma yaz: ${pngPath}. Görüntü alamazsan son yanıtında nedenini açıkla.`;
    }
    if (prompt.trim() && decisions) {
      await writeFile(reply, await runCodexSession(project, result, prompt, askByMail), { flag: 'wx' });
    } else if (prompt.trim()) {
      await run(process.env.REMOTER_CODEX || 'codex', args, prompt);
    } else {
      await writeFile(reply, explorer ? 'Proje klasörünün Dosya Gezgini görüntüsü istendi.\n'
        : preview ? 'Local preview screenshot requested.\n' : 'Requested files are listed below.\n', 'utf8');
    }
    await access(reply);
    let screenshot = false;
    if (job.screenshot || explorer || preview) {
      if (explorer) {
        try {
          if (!process.env.REMOTER_GUI_EXE) throw new Error('Remoter görevini EXE penceresinden başlat.');
          const errorFile = join(result, 'explorer-error.txt');
          await run(process.env.REMOTER_GUI_EXE, ['--capture-explorer', project, pngPath, errorFile],
            undefined, AbortSignal.timeout(25000)).catch(async error => {
              const detail = await readFile(errorFile, 'utf8').catch(() => error.message);
              throw new Error(detail);
            });
        } catch (error) {
          await appendFile(reply, `\n\nDosya Gezgini görüntülenemedi: ${error.message}\n`);
        }
      }
      if (preview) {
        try {
          await capturePreview(preview, pngPath, run);
        } catch (error) {
          await appendFile(reply, `\n\nYerel önizleme görüntülenemedi: ${error.message}\n`);
        }
      }
      const png = await readFile(pngPath).catch(error => {
        if (error.code !== 'ENOENT') throw error;
      });
      screenshot = png?.subarray(0, 8).equals(Buffer.from('89504e470d0a1a0a', 'hex')) ?? false;
    }
    status = { ok: true, screenshotRequested: job.screenshot === true || explorer || Boolean(preview), screenshot };
  } catch (error) {
    status = { ok: false, error: error.message };
  }
  const temporaryStatus = join(result, 'status.tmp');
  await writeFile(temporaryStatus, JSON.stringify(status, null, 2) + '\n', 'utf8');
  await rename(temporaryStatus, join(result, 'status.json'));
}

do {
  const entries = await readdir(inbox, { withFileTypes: true });
  const jobs = entries
    .filter(entry => entry.isFile() && jobName.test(entry.name) && (!mailJob || entry.name === mailJob))
    .map(entry => entry.name)
    .sort();
  for (const name of jobs) await processJob(name);
  if (mode === '--watch') await delay(3000);
} while (mode === '--watch');

if (approvalInput) {
  approvalInput.close();
  process.stdin.pause();
}
