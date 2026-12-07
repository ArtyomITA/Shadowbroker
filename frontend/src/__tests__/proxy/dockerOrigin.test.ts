import { afterEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { isAllowedBrowserRequest, requestOwnOrigin } from '@/lib/requestOrigin';

afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

// The Docker image runs the standalone server with HOSTNAME=0.0.0.0, so the
// server's own URL is http://0.0.0.0:3000 while the browser is on
// http://localhost:3000 (or the node's LAN name).
const DOCKER_URL = 'http://0.0.0.0:3000/api/wormhole/join';

function dockerRequest(host: string, origin: string, site = 'same-origin') {
  return new NextRequest(DOCKER_URL, {
    method: 'POST',
    headers: { host, origin, 'sec-fetch-site': site, 'content-type': 'application/json' },
    body: '{}',
  });
}

describe('same-origin check behind a 0.0.0.0 bind', () => {
  it('uses the Host the browser connected to', () => {
    expect(requestOwnOrigin(dockerRequest('localhost:3000', 'http://localhost:3000'))).toBe('http://localhost:3000');
  });

  it.each(['localhost:3000', '127.0.0.1:3000', 'mynode.lan:3000', '[::1]:3000'])('allows the UI served from %s', (host) => {
    expect(isAllowedBrowserRequest(dockerRequest(host, 'http://' + host))).toBe(true);
  });

  it('still denies a foreign page', () => {
    expect(isAllowedBrowserRequest(dockerRequest('localhost:3000', 'https://attacker.example', 'cross-site'))).toBe(false);
  });

  it('ignores a malformed Host header', () => {
    expect(requestOwnOrigin(dockerRequest('evil.example/x', 'http://localhost:3000'))).toBe('http://0.0.0.0:3000');
  });
});

// Vergilius (scheda 61): the operator-client token block of upstream 0b2f987 is not ported
// (its backend half is missing; loopback trust replaces it), so its two tests are left out.
