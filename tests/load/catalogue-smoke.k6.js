// k6 smoke load test (Lab 9): key endpoint GET /events (catalogue) under a small steady load,
// plus a light login scenario (PBKDF2 is deliberately slow). Thresholds make k6 exit non-zero.
//
//   k6 run tests/load/catalogue-smoke.k6.js                       # API on http://127.0.0.1:8000
//   docker run --rm -i --network host -e BASE_URL=http://127.0.0.1:8000/api/v1 grafana/k6 run - < tests/load/catalogue-smoke.k6.js
import http from "k6/http";
import { check, group, sleep } from "k6";

const BASE = (__ENV.BASE_URL || "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");
const QUERIES = ["", "&event_type=hackathon", "&tag=ai", "&only_available=true", "&sort=popular", "&q=meetup", "&page=2&limit=3"];

export const options = {
  scenarios: {
    catalogue: {
      executor: "ramping-vus",
      exec: "catalogue",
      startVUs: 1,
      stages: [
        { duration: "10s", target: 10 },
        { duration: "30s", target: 10 },
        { duration: "5s", target: 0 },
      ],
    },
    login: { executor: "constant-arrival-rate", exec: "login", rate: 2, timeUnit: "1s", duration: "40s", preAllocatedVUs: 4 },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
    "http_req_duration{scenario:catalogue}": ["p(95)<500", "p(99)<1000"],
    "http_req_duration{scenario:login}": ["p(95)<1500"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

export function setup() {
  const health = http.get(`${BASE}/health`);
  if (health.status !== 200) throw new Error(`API is not healthy: ${health.status}`);
  const page = http.get(`${BASE}/events?limit=100`).json();
  return { ids: page.items.map((e) => e.id) };
}

export function catalogue(data) {
  group("GET /events (каталог)", () => {
    const query = QUERIES[Math.floor(Math.random() * QUERIES.length)];
    const res = http.get(`${BASE}/events?limit=12${query}`, { tags: { name: "GET /events" } });
    check(res, {
      "status 200": (r) => r.status === 200,
      "has items and total": (r) => Array.isArray(r.json("items")) && typeof r.json("total") === "number",
    });
  });
  group("GET /events/{id}", () => {
    const id = data.ids[Math.floor(Math.random() * data.ids.length)];
    const res = http.get(`${BASE}/events/${id}`, { tags: { name: "GET /events/{id}" } });
    check(res, { "event 200": (r) => r.status === 200, "has ETag": (r) => !!r.headers.Etag });
  });
  sleep(0.5);
}

export function login() {
  const res = http.post(`${BASE}/auth/login`, JSON.stringify({ email: "artem@example.invalid", password: "campusmeet2026" }), {
    headers: { "Content-Type": "application/json" },
    tags: { name: "POST /auth/login" },
  });
  check(res, { "login 200": (r) => r.status === 200, "access token": (r) => !!r.json("access_token") });
}
