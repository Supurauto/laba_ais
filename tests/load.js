import http from "k6/http";
import { check, sleep } from "k6";
import { Counter } from "k6/metrics";

const base = "http://host.docker.internal";
const jsonHeaders = { "Content-Type": "application/json" };

const limited = new Counter("responses_429");
const ordersCreated = new Counter("orders_created");

// настройка сценариев нагрузки
export const options = {
  scenarios: {
    shopping: {
      executor: "ramping-vus", // сценарий с постепенным увеличением нагрузки
      startVUs: 20,
      stages: [
        { duration: "30s", target: 20 },
        { duration: "30s", target: 35 },
        { duration: "30s", target: 50 },
        { duration: "30s", target: 50 },
      ],
      gracefulRampDown: "5s",
    },
  },
  summaryTrendStats: ["avg", "p(50)", "p(95)", "p(99)", "max"],
};

function passed(response, expected, step) {
  limited.add(response.status === 429 ? 1 : 0, { step });
  return check(response, {
    [`${step}: HTTP ${expected}`]: (r) => r.status === expected,
  });
}

export function setup() {
  const runId = Date.now();
  const credentials = {
    email: `k6-${runId}@example.com`,
    password: `Lab9-${runId}-test`,
  };
  // регистрация нового пользователя
  const response = http.post(
    `${base}/api/auth/register`,
    JSON.stringify(credentials),
    { headers: jsonHeaders },
  );

  if (response.status !== 201) {
    throw new Error(`Registration: HTTP ${response.status}. ${response.body}`);
  }

  return { credentials, userId: response.json("user.id") };
}

export default function (data) {
  try {
    // авторизация пользователя и получение JWT
    const login = http.post(
      `${base}/api/auth/login`,
      JSON.stringify(data.credentials),
      { headers: jsonHeaders },
    );
    if (!passed(login, 200, "login")) return;
    
    const headers = {
      ...jsonHeaders,
      Authorization: `Bearer ${login.json("access_token")}`,
    };
    
    // получение товара из каталога
    const catalog = http.get(`${base}/api/catalog/products?limit=1`, {
      headers,
    });
    if (!passed(catalog, 200, "catalog")) return;

    const book = catalog.json("products.0");
    if (!check(book, { "catalog: product found": (p) => Boolean(p && p.id) })) {
      return;
    }

    // создание заказа
    const order = http.post(
      `${base}/orders`,
      JSON.stringify({
        userId: data.userId,
        items: [{ productId: book.id, quantity: 1 }],
        totalAmount: book.price,
        autoPay: true,
        simulatePaymentFailure: false,
      }),
      { headers },
    );

    if (passed(order, 201, "order")) {
      ordersCreated.add(1);
    }
  } finally {
    sleep(2);
  }
}
