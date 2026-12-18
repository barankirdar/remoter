import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';

export async function runCodexSession(project, output, prompt, ask) {
  const child = spawn(process.env.REMOTER_CODEX || 'codex', ['app-server', '--listen', 'stdio://'], {
    cwd: project, windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'],
  });
  const exited = new Promise(resolve => {
    child.once('error', error => resolve(error));
    child.once('exit', code => resolve(new Error(`Codex App Server stopped (${code}).`)));
  });
  child.stdin.on('error', () => {});
  const lines = createInterface({ input: child.stdout });
  const reader = lines[Symbol.asyncIterator]();
  const send = message => child.stdin.write(JSON.stringify(message) + '\n');
  const changes = new Map();
  let threadId;
  let turnId;
  let finalText;

  async function next() {
    const line = await Promise.race([reader.next(), exited]);
    if (line instanceof Error) throw line;
    if (line.done) throw new Error('Codex App Server closed the connection.');
    return JSON.parse(line.value);
  }

  async function handle(message) {
    const { method, id, params = {} } = message;
    const item = params.item;
    if (method === 'turn/started' && params.threadId === threadId) turnId = params.turn.id;
    if (method === 'item/started' && item?.type === 'fileChange') changes.set(item.id, item.changes);
    if (method === 'item/completed' && item?.type === 'agentMessage' && params.threadId === threadId) {
      finalText = item.text;
    }
    if (id === undefined || !method) return;

    const sameTurn = params.threadId === threadId && params.turnId === turnId && Boolean(turnId);
    const decisions = params.availableDecisions;
    const offersAccept = !Array.isArray(decisions) || decisions.includes('accept');
    const command = method === 'item/commandExecution/requestApproval';
    const file = method === 'item/fileChange/requestApproval';
    const diff = changes.get(params.itemId);
    const action = command && params.command && params.cwd &&
        !params.networkApprovalContext && !params.additionalPermissions
      ? { command: params.command, cwd: params.cwd }
      : file && !params.grantRoot && diff?.length && diff.every(change => change.path && typeof change.diff === 'string')
        ? { changes: diff }
        : null;
    if ((command || file) && sameTurn && action && offersAccept) {
      const decision = await ask({ action, reason: params.reason });
      send({ id, result: { decision: decision === 'accept' ? 'accept' : 'decline' } });
      return;
    }

    await ask({ local: true, method });
    if (command || file) send({ id, result: { decision: 'decline' } });
    else if (method === 'item/permissions/requestApproval') send({ id, result: { permissions: {}, scope: 'turn' } });
    else if (method === 'mcpServer/elicitation/request') send({ id, result: { action: 'decline', content: null } });
    else send({ id, error: { code: -32601, message: 'Use the local Codex app for this request.' } });
  }

  async function request(id, method, params) {
    send({ id, method, params });
    while (true) {
      const message = await next();
      if (message.id === id && !message.method) {
        if (message.error) throw new Error(message.error.message);
        return message.result;
      }
      await handle(message);
    }
  }

  try {
    // Ask for full approval metadata so we can route additional access to local confirmation.
    await request(1, 'initialize', {
      clientInfo: { name: 'remoter', version: '1.0.0' },
      capabilities: { experimentalApi: true },
    });
    send({ method: 'initialized' });
    const started = await request(2, 'thread/start', {
      cwd: project, sandbox: 'workspace-write', approvalPolicy: 'on-request', approvalsReviewer: 'user',
    });
    threadId = started.thread.id;
    const turn = await request(3, 'turn/start', {
      threadId, cwd: project, input: [{ type: 'text', text: prompt }],
      sandboxPolicy: { type: 'workspaceWrite', writableRoots: [project, output], networkAccess: false },
    });
    turnId = turn.turn.id;
    while (true) {
      const message = await next();
      if (message.method === 'turn/completed' && message.params.threadId === threadId &&
          message.params.turn.id === turnId) {
        const { status, error } = message.params.turn;
        if (status !== 'completed') throw new Error(error?.message || `Codex turn: ${status}`);
        return finalText || 'Codex completed the task without a text summary.';
      }
      await handle(message);
    }
  } finally {
    lines.close();
    child.stdin.end();
    child.kill();
  }
}
