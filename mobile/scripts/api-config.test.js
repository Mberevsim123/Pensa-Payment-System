const assert = require('node:assert/strict');
const { test } = require('node:test');
const { validateApiUrl } = require('./api-config');

test('public builds accept a public HTTPS origin', () => {
  assert.equal(validateApiUrl('https://api.pensa.ng/', 'public'), 'https://api.pensa.ng');
});

test('public builds reject HTTP, LAN, emulator and placeholder endpoints', () => {
  for (const url of ['http://api.pensa.ng', 'https://localhost', 'https://192.168.1.2:8000', 'https://10.0.2.2', 'https://172.16.0.1', 'https://api.your-domain.ng']) {
    assert.throws(() => validateApiUrl(url, 'public'), undefined, url);
  }
});

test('local builds can connect to a Wi-Fi backend', () => {
  assert.equal(validateApiUrl('http://192.168.1.20:8000', 'local'), 'http://192.168.1.20:8000');
});

test('API origins reject paths, credentials and malformed values', () => {
  for (const url of ['bad', 'file:///etc/hosts', 'https://user:pass@api.pensa.ng', 'https://api.pensa.ng/api/v1', 'https://api.pensa.ng?token=secret', 'https://api.pensa.ng#fragment']) {
    assert.throws(() => validateApiUrl(url, 'public'), undefined, url);
  }
});
