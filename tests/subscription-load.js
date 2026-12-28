import http from 'k6/http';
import { check, fail, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

const base = (__ENV.BASE_URL || 'http://host.docker.internal').replace(/\/$/, '');
const headers = { 'Content-Type': 'application/json' };
const quick = __ENV.K6_QUICK === 'true';
const quantity = 2;
const cycleTimeoutMs = 60000;

const delivered = new Counter('subscriptions_delivered');
const limited = new Counter('responses_429');
const cycleSuccess = new Rate('subscription_cycle_success');
const cycleDuration = new Trend('subscription_delivery_duration', true);
const pollResponse = http.expectedStatuses(200, 404);

export const options = {
  scenarios: {
    surprise_books: quick
      ? { executor: 'shared-iterations', vus: 1, iterations: 3, maxDuration: '4m' }
      : {
          executor: 'ramping-arrival-rate',
          startRate: 6,
          timeUnit: '1m',
          preAllocatedVUs: 12,
          maxVUs: 35,
          stages: [
            { duration: '30s', target: 12 },
            { duration: '1m', target: 30 },
            { duration: '30s', target: 0 },
          ],
          gracefulStop: '70s',
        },
  },
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
  thresholds: {
    checks: ['rate>0.98'],
    http_req_failed: ['rate<0.02'],
    responses_429: ['count==0'],
    subscription_cycle_success: ['rate>0.95'],
    subscription_delivery_duration: ['p(95)<30000'],
    subscriptions_delivered: ['count>0'],
    ...(quick ? {} : { dropped_iterations: ['count==0'] }),
  },
};

function request(method, path, body, requestHeaders, name, responseCallback) {
  const params = { headers: requestHeaders, tags: { name }, timeout: '5s' };
  if (responseCallback) params.responseCallback = responseCallback;

  const response = http.request(
    method, base + path, body === null ? null : JSON.stringify(body), params,
  );
  limited.add(response.status === 429 ? 1 : 0);
  return response;
}

export function setup() {
  const runId = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  const credentials = { email: `k6-sub-${runId}@example.com`, password: `K6-${runId}!` };
  const registration = request('POST', '/api/auth/register', credentials, headers, 'register');
  if (registration.status !== 201) fail(`Registration HTTP ${registration.status}`);

  const login = request('POST', '/api/auth/login', credentials, headers, 'login');
  if (login.status !== 200 || !login.json('access_token')) {
    fail(`Login HTTP ${login.status}. Check the Gateway login limit.`);
  }
  return { headers: { ...headers, Authorization: `Bearer ${login.json('access_token')}` } };
}

function waitFor(path, requestHeaders, name, deadline, ready, mayBeMissing = false) {
  while (Date.now() < deadline) {
    const response = request('GET', path, null, requestHeaders, name,
      mayBeMissing ? pollResponse : undefined);
    if (response.status === 200) {
      const data = response.json();
      const result = ready(data);
      if (result) return result;
    } else if (response.status !== 404 || !mayBeMissing) {
      return null;
    }
    sleep(2);
  }
  return null;
}

function itemKey(items) {
  return items.map(({ productId, quantity }) => `${productId}:${quantity}`).sort().join(',');
}

function verifyDelivery(id, requestHeaders, deadline) {
  const cycle = waitFor(`/api/subscriptions/${id}/cycles`, requestHeaders, 'poll subscription cycles',
    deadline, (cycles) => cycles.find((entry) => entry.published));
  const event = cycle && cycle.event;
  const payload = event && event.payload;
  if (!check(payload, {
    'cycle published with two distinct books': (value) =>
      event && event.eventType === 'SubscriptionCycleDue' && event.orderId &&
      value && value.subscriptionId === id && Array.isArray(value.items) &&
      value.items.length === quantity && value.items.every((item) => item.quantity === 1) &&
      new Set(value.items.map((item) => item.productId)).size === quantity,
  })) {
    return false;
  }

  const orderId = event.orderId;
  const order = waitFor(`/orders/${orderId}`, requestHeaders, 'poll order', deadline,
    (value) => ['CONFIRMED', 'CANCELLED'].includes(value.status) && value, true);
  if (!check(order, {
    'order confirmed with the published items and total': (value) =>
      value && value.status === 'CONFIRMED' && value.subscriptionId === id &&
      value.cycleId === payload.cycleId && Array.isArray(value.items) &&
      itemKey(value.items) === itemKey(payload.items) && value.totalAmount === payload.totalAmount,
  })) {
    return false;
  }

  const delivery = waitFor(`/api/deliveries/${orderId}`, requestHeaders, 'poll delivery', deadline,
    (value) => value.status === 'CREATED' && value.trackingNumber && value, true);
  return check(delivery, { 'delivery created for the order': (value) => value && value.orderId === orderId });
}

export default function ({ headers: requestHeaders }) {
  const start = Date.now();
  const deadline = start + cycleTimeoutMs;
  let id;
  let success = false;

  // Keep early returns in verifyDelivery to avoid the Sobek panic tracked in grafana/k6#5713.
  try {
    const response = request(
      'POST', '/api/subscriptions', { quantity, intervalDays: 30 },
      requestHeaders, 'create subscription',
    );
    const subscription = response.status === 201 ? response.json() : null;
    id = subscription && subscription.id;
    const active = check(Boolean(id && subscription.status === 'ACTIVE'), {
      'subscription created and active': (value) => value,
    });
    success = active && verifyDelivery(id, requestHeaders, deadline);
    if (success) {
      cycleDuration.add(Date.now() - start);
      delivered.add(1);
    }
  } finally {
    cycleSuccess.add(success);
    if (id) {
      const response = request(
        'POST', `/api/subscriptions/${id}/cancel`, null, requestHeaders, 'cancel subscription',
      );
      check(response, {
        'test subscription cancelled': (value) =>
          value.status === 200 && value.json('status') === 'CANCELLED',
      });
    }
  }
}
