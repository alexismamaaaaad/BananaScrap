const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const {
  buildResultEmail,
  buildResultEmailHtml,
  createServer,
  readResendApiKey,
} = require("../server");

const PROJECT_DIRECTORY = path.resolve(__dirname, "..");

async function createTestApp(t, sendPrizeEmail = async () => {}) {
  const dataDirectory = fs.mkdtempSync(path.join(os.tmpdir(), "banana-roulette-"));
  fs.writeFileSync(
    path.join(dataDirectory, "reservations.json"),
    JSON.stringify([
      {
        reservationNumber: "RES-0042",
        reservationName: "Élodie Martin",
      },
    ]),
  );
  fs.writeFileSync(path.join(dataDirectory, "results.json"), "[]");
  fs.copyFileSync(
    path.join(PROJECT_DIRECTORY, "data", "prizes.json"),
    path.join(dataDirectory, "prizes.json"),
  );

  const server = createServer({ dataDirectory, sendPrizeEmail });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(async () => {
    await new Promise((resolve, reject) => {
      server.close((error) => (error ? reject(error) : resolve()));
    });
    fs.rmSync(dataDirectory, { recursive: true, force: true });
  });

  return {
    baseUrl: `http://127.0.0.1:${server.address().port}`,
    dataDirectory,
  };
}

async function apiRequest(baseUrl, endpoint, { method = "GET", token, body } = {}) {
  const headers = {};
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(`${baseUrl}${endpoint}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return {
    status: response.status,
    payload: await response.json(),
  };
}

test("reservation login is accent- and case-insensitive, then allows one stored spin", async (t) => {
  let sentEmails = 0;
  const { baseUrl, dataDirectory } = await createTestApp(t, async () => {
    sentEmails += 1;
  });
  const login = await apiRequest(baseUrl, "/api/login", {
    method: "POST",
    body: {
      reservationNumber: " res-0042 ",
      reservationName: "elodie   martin",
    },
  });

  assert.equal(login.status, 200);
  assert.equal(login.payload.prizes.length, 50);
  assert.equal(login.payload.prizes.filter((prize) => prize.tier === "big").length, 1);
  assert.equal(
    login.payload.prizes.find((prize) => prize.tier === "big").label,
    "Raquette de padel HEAD — valeur 100 €",
  );
  assert.equal(
    login.payload.prizes.filter((prize) => prize.tier === "medium").length,
    10,
  );
  assert.equal(
    login.payload.prizes.find((prize) => prize.tier === "medium").label,
    "Crédits 20 € + boîte de balles",
  );
  assert.equal(login.payload.prizes.filter((prize) => prize.tier === "small").length, 39);
  assert.equal(
    login.payload.prizes.find((prize) => prize.tier === "small").label,
    "Crédits 5 €",
  );

  const secondLogin = await apiRequest(baseUrl, "/api/login", {
    method: "POST",
    body: {
      reservationNumber: "RES-0042",
      reservationName: "Élodie Martin",
    },
  });
  const attempts = await Promise.all([
    apiRequest(baseUrl, "/api/spin", {
      method: "POST",
      token: login.payload.token,
      body: {},
    }),
    apiRequest(baseUrl, "/api/spin", {
      method: "POST",
      token: secondLogin.payload.token,
      body: {},
    }),
  ]);

  assert.deepEqual(
    attempts.map((attempt) => attempt.status).sort(),
    [200, 409],
  );
  assert.equal(sentEmails, 0);
  const notification = await apiRequest(baseUrl, "/api/notify", {
    method: "POST",
    token: login.payload.token,
  });
  assert.equal(notification.status, 200);
  const storedResults = JSON.parse(
    fs.readFileSync(
      path.join(dataDirectory, "results.json"),
      "utf8",
    ),
  );
  assert.equal(storedResults.length, 1);
  assert.equal(storedResults[0].reservationNumber, "RES-0042");
  assert.equal(storedResults[0].emailStatus, "sent");
  assert.equal(sentEmails, 1);
});

test("a failed result email can be retried without drawing another prize", async (t) => {
  let attempts = 0;
  const { baseUrl, dataDirectory } = await createTestApp(t, async () => {
    attempts += 1;
    if (attempts === 1) {
      throw new Error("Resend unavailable");
    }
  });
  const login = await apiRequest(baseUrl, "/api/login", {
    method: "POST",
    body: {
      reservationNumber: "RES-0042",
      reservationName: "Élodie Martin",
    },
  });

  const spin = await apiRequest(baseUrl, "/api/spin", {
    method: "POST",
    token: login.payload.token,
    body: {},
  });
  assert.equal(spin.status, 200);
  assert.equal(spin.payload.result.emailStatus, "pending");

  const failedDelivery = await apiRequest(baseUrl, "/api/notify", {
    method: "POST",
    token: login.payload.token,
  });
  assert.equal(failedDelivery.status, 502);
  assert.equal(failedDelivery.payload.result.emailStatus, "failed");
  const drawnPrizeId = failedDelivery.payload.result.prizeId;

  const retriedDelivery = await apiRequest(baseUrl, "/api/notify", {
    method: "POST",
    token: login.payload.token,
  });
  assert.equal(retriedDelivery.status, 200);
  assert.equal(retriedDelivery.payload.result.emailStatus, "sent");
  assert.equal(retriedDelivery.payload.result.prizeId, drawnPrizeId);
  assert.equal(attempts, 2);

  const storedResults = JSON.parse(
    fs.readFileSync(path.join(dataDirectory, "results.json"), "utf8"),
  );
  assert.equal(storedResults.length, 1);
  assert.ok(storedResults[0].emailSentAt);
});

test("Resend key can be read from .env without exposing other values", (t) => {
  const workspaceDirectory = fs.mkdtempSync(path.join(os.tmpdir(), "banana-env-"));
  fs.writeFileSync(
    path.join(workspaceDirectory, ".env"),
    "OTHER_SECRET=do-not-load\nRESEND_API_KEY=\"test-resend-key\" # local only\n",
  );
  t.after(() => fs.rmSync(workspaceDirectory, { recursive: true, force: true }));

  assert.equal(readResendApiKey(workspaceDirectory), "test-resend-key");
});

test("result notification is a formatted HTML table with escaped reservation data", () => {
  const result = {
    reservationNumber: "RES-0042",
    reservationName: "<script>alert(1)</script>",
    prizeLabel: "Crédits 5 €",
    prizeTier: "small",
    playedAt: "2026-12-31T00:07:18.074Z",
  };
  const email = buildResultEmail(result);
  const html = buildResultEmailHtml(result);

  assert.deepEqual(email.to, ["roc4invest@gmail.com"]);
  assert.equal(email.from, "Banana_Stats@resend.dev");
  assert.match(html, /<table role="presentation"/);
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.doesNotMatch(html, /<script>alert\(1\)<\/script>/);
});

test("invalid reservation details are rejected without revealing which field failed", async (t) => {
  const { baseUrl } = await createTestApp(t);
  const response = await apiRequest(baseUrl, "/api/login", {
    method: "POST",
    body: {
      reservationNumber: "RES-0042",
      reservationName: "Un autre nom",
    },
  });

  assert.equal(response.status, 401);
  assert.equal(response.payload.error, "Réservation introuvable. Vérifie les informations saisies.");
});

test("reservation and result JSON files are not served publicly", async (t) => {
  const { baseUrl } = await createTestApp(t);
  const response = await fetch(`${baseUrl}/data/reservations.json`);
  const pageResponse = await fetch(baseUrl);
  const scriptResponse = await fetch(`${baseUrl}/app.js`);
  const logoResponse = await fetch(`${baseUrl}/assets/LogoBananaPadel.png`);
  const fontResponse = await fetch(`${baseUrl}/fonts/Montserrat-Regular.ttf`);

  assert.equal(response.status, 404);
  assert.equal(pageResponse.headers.get("cache-control"), "no-store");
  assert.equal(scriptResponse.headers.get("cache-control"), "no-store");
  assert.equal(logoResponse.status, 200);
  assert.equal(fontResponse.status, 200);
});
