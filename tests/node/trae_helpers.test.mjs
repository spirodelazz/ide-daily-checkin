import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { macAppExecutable } from '../../scripts/trae_auth.mjs';
import { postJson } from '../../scripts/trae_checkin_api.mjs';

test('macAppExecutable reads CFBundleExecutable from Info.plist', { skip: process.platform !== 'darwin' }, () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'trae-app-'));
  const app = path.join(tmp, 'Trae CN.app');
  const macos = path.join(app, 'Contents', 'MacOS');
  fs.mkdirSync(macos, { recursive: true });
  const exe = path.join(macos, 'Trae CN');
  fs.writeFileSync(exe, '');
  fs.writeFileSync(
    path.join(app, 'Contents', 'Info.plist'),
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n' +
    '<plist version="1.0"><dict><key>CFBundleExecutable</key><string>Trae CN</string></dict></plist>\n',
  );
  try {
    assert.equal(macAppExecutable(app), exe);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('macAppExecutable falls back to Contents/MacOS/Electron', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'trae-app-'));
  const app = path.join(tmp, 'Trae CN.app');
  const macos = path.join(app, 'Contents', 'MacOS');
  fs.mkdirSync(macos, { recursive: true });
  const exe = path.join(macos, 'Electron');
  fs.writeFileSync(exe, '');
  try {
    assert.equal(macAppExecutable(app), exe);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('macAppExecutable returns null when the app is absent', () => {
  assert.equal(macAppExecutable(path.join(os.tmpdir(), 'no-such-trae-app-xyz')), null);
});

test('postJson sends JSON and parses the response', async () => {
  let seen = null;
  const server = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', () => {
      seen = { method: req.method, body: raw, auth: req.headers.authorization };
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ code: 0, message: 'success' }));
    });
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const host = `http://127.0.0.1:${server.address().port}`;
  try {
    const result = await postJson(host, '/trae/api/test', {
      'Content-Type': 'application/json',
      Authorization: 'Cloud-IDE-JWT token',
    });
    assert.equal(result.http, 200);
    assert.deepEqual(result.body, { code: 0, message: 'success' });
    assert.equal(seen.method, 'POST');
    assert.equal(seen.body, '{}');
    assert.equal(seen.auth, 'Cloud-IDE-JWT token');
  } finally {
    server.close();
  }
});

test('postJson aborts when the server never responds', async () => {
  const server = http.createServer(() => { /* 故意不回应，等客户端超时 */ });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const host = `http://127.0.0.1:${server.address().port}`;
  try {
    await assert.rejects(
      () => postJson(host, '/trae/api/slow', { 'Content-Type': 'application/json' }, 100),
      (err) => err.name === 'TimeoutError' || err.name === 'AbortError' || err.code === 'ABORT_ERR',
    );
  } finally {
    if (typeof server.closeAllConnections === 'function') server.closeAllConnections();
    server.close();
  }
});
