// Load test for the shortener: create links and follow redirects.
// Thresholds are the pass/fail limits. If one is crossed, k6 exits non-zero
// and CI fails.
import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8080';
const P95_MS = __ENV.P95_MS || '250';

export const options = {
  scenarios: {
    shorten_and_follow: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '20s', target: 10 },
        { duration: '40s', target: 10 },
        { duration: '10s', target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    'http_req_duration{name:create}': [`p(95)<${P95_MS}`],
    'http_req_duration{name:follow}': [`p(95)<${P95_MS}`],
    checks: ['rate>0.99'],
  },
};

export default function () {
  const created = http.post(
    `${BASE_URL}/links`,
    JSON.stringify({ url: `https://example.com/k6/${__VU}/${__ITER}` }),
    { headers: { 'Content-Type': 'application/json' }, tags: { name: 'create' } },
  );
  check(created, { 'create returns 201': (r) => r.status === 201 });

  const code = created.json('code');
  const followed = http.get(`${BASE_URL}/${code}`, { redirects: 0, tags: { name: 'follow' } });
  check(followed, { 'follow returns 307': (r) => r.status === 307 });

  sleep(0.5);
}
