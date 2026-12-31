const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

const PROJECT_DIRECTORY = __dirname;
const WORKSPACE_DIRECTORY = path.resolve(PROJECT_DIRECTORY, "..");
const DATA_DIRECTORY = path.join(PROJECT_DIRECTORY, "data");
const PUBLIC_DIRECTORY = path.join(PROJECT_DIRECTORY, "public");
const SESSION_LIFETIME_MS = 12 * 60 * 60 * 1000;
const REQUEST_BODY_LIMIT = 8 * 1024;
const EXPECTED_PRIZE_COUNTS = { big: 1, medium: 10, small: 39 };

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function normalizeField(value) {
  if (typeof value !== "string") {
    return "";
  }

  return value
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .trim()
    .replace(/\s+/gu, " ")
    .toLocaleLowerCase("fr-FR");
}

function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function readArray(filePath, label) {
  const value = readJson(filePath);
  if (!Array.isArray(value)) {
    throw new Error(`${label} doit contenir un tableau JSON.`);
  }
  return value;
}

function buildPrizeSegments(dataDirectory = DATA_DIRECTORY) {
  const config = readJson(path.join(dataDirectory, "prizes.json"));
  if (!config || !Array.isArray(config.tiers)) {
    throw new Error("La configuration des lots doit contenir un tableau tiers.");
  }

  const counts = {};
  for (const tier of config.tiers) {
    if (
      !tier ||
      typeof tier.tier !== "string" ||
      typeof tier.label !== "string" ||
      !tier.label.trim() ||
      !Number.isInteger(tier.count) ||
      tier.count < 0
    ) {
      throw new Error("Configuration de lot invalide.");
    }
    if (counts[tier.tier] !== undefined) {
      throw new Error(`Le niveau de lot ${tier.tier} est déclaré plusieurs fois.`);
    }
    counts[tier.tier] = tier.count;
  }

  for (const [tier, expectedCount] of Object.entries(EXPECTED_PRIZE_COUNTS)) {
    if (counts[tier] !== expectedCount) {
      throw new Error(
        `La roue doit contenir ${expectedCount} lot(s) de niveau ${tier}.`,
      );
    }
  }
  if (Object.keys(counts).length !== Object.keys(EXPECTED_PRIZE_COUNTS).length) {
    throw new Error("La configuration contient un niveau de lot inconnu.");
  }

  const tierByName = new Map(config.tiers.map((tier) => [tier.tier, tier]));
  const segments = Array(50).fill(null);
  const bigPrize = tierByName.get("big");
  segments[0] = {
    id: "big-01",
    tier: "big",
    label: bigPrize.label.trim(),
  };

  const mediumPrize = tierByName.get("medium");
  for (let index = 0; index < mediumPrize.count; index += 1) {
    const position = Math.round(((index + 1) * 49) / (mediumPrize.count + 1));
    segments[position] = {
      id: `medium-${String(index + 1).padStart(2, "0")}`,
      tier: "medium",
      label: mediumPrize.label.trim(),
    };
  }

  const smallPrize = tierByName.get("small");
  let smallIndex = 0;
  for (let index = 0; index < segments.length; index += 1) {
    if (segments[index] === null) {
      smallIndex += 1;
      segments[index] = {
        id: `small-${String(smallIndex).padStart(2, "0")}`,
        tier: "small",
        label: smallPrize.label.trim(),
      };
    }
  }

  return segments;
}

function validateReservations(reservations) {
  const seen = new Set();
  for (const reservation of reservations) {
    if (
      !reservation ||
      typeof reservation.reservationNumber !== "string" ||
      !reservation.reservationNumber.trim() ||
      typeof reservation.reservationName !== "string" ||
      !reservation.reservationName.trim()
    ) {
      throw new Error(
        "Chaque réservation doit contenir reservationNumber et reservationName.",
      );
    }

    const normalizedNumber = normalizeField(reservation.reservationNumber);
    if (seen.has(normalizedNumber)) {
      throw new Error(
        `Le numéro de réservation ${reservation.reservationNumber} est en double.`,
      );
    }
    seen.add(normalizedNumber);
  }
}

function writeJsonAtomically(filePath, value) {
  const temporaryPath = path.join(
    path.dirname(filePath),
    `.${path.basename(filePath)}.${crypto.randomUUID()}.tmp`,
  );

  try {
    fs.writeFileSync(temporaryPath, `${JSON.stringify(value, null, 2)}\n`, {
      encoding: "utf8",
      flag: "wx",
    });
    fs.renameSync(temporaryPath, filePath);
  } catch (error) {
    fs.rmSync(temporaryPath, { force: true });
    throw error;
  }
}

function ensureJsonFile(filePath) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  try {
    fs.writeFileSync(filePath, "[]\n", { encoding: "utf8", flag: "wx" });
  } catch (error) {
    if (error.code !== "EEXIST") {
      throw error;
    }
  }
}

function readRequestJson(request) {
  return new Promise((resolve, reject) => {
    let body = "";
    let bodySize = 0;

    request.setEncoding("utf8");
    request.on("data", (chunk) => {
      bodySize += Buffer.byteLength(chunk, "utf8");
      if (bodySize > REQUEST_BODY_LIMIT) {
        reject(new HttpError(413, "Requête trop volumineuse."));
        return;
      }
      body += chunk;
    });
    request.on("error", reject);
    request.on("end", () => {
      if (bodySize > REQUEST_BODY_LIMIT) {
        return;
      }
      if (!request.headers["content-type"]?.includes("application/json")) {
        reject(new HttpError(415, "Le contenu doit être du JSON."));
        return;
      }

      try {
        const parsed = JSON.parse(body);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          reject(new HttpError(400, "Corps JSON invalide."));
          return;
        }
        resolve(parsed);
      } catch {
        reject(new HttpError(400, "Corps JSON invalide."));
      }
    });
  });
}

function sendJson(response, status, payload) {
  response.writeHead(status, {
    "Cache-Control": "no-store",
    "Content-Type": "application/json; charset=utf-8",
  });
  response.end(JSON.stringify(payload));
}

function findResult(results, reservationNumber) {
  const normalizedNumber = normalizeField(reservationNumber);
  return results.find(
    (result) => normalizeField(result.reservationNumber) === normalizedNumber,
  ) ?? null;
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/gu, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

function buildResultEmailHtml(result) {
  const tierLabels = {
    big: "Gros lot",
    medium: "Lot moyen",
    small: "Petit lot",
  };
  const rows = [
    ["Réservation", result.reservationNumber],
    ["Nom", result.reservationName],
    ["Lot remporté", result.prizeLabel],
    ["Catégorie", tierLabels[result.prizeTier] ?? result.prizeTier],
    [
      "Date du tirage",
      new Intl.DateTimeFormat("fr-FR", {
        dateStyle: "long",
        timeStyle: "short",
        timeZone: "Europe/Paris",
      }).format(new Date(result.playedAt)),
    ],
  ];
  const tableRows = rows.map(([label, value], index) => `
    <tr style="background:${index % 2 === 0 ? "#f3f8ff" : "#ffffff"}">
      <th align="left" style="padding:13px 15px;color:#52677d;font-size:13px;border-bottom:1px solid #e5edf5">${escapeHtml(label)}</th>
      <td align="right" style="padding:13px 15px;color:#0b2e57;font-size:14px;font-weight:700;border-bottom:1px solid #e5edf5">${escapeHtml(value)}</td>
    </tr>`).join("");

  return `
    <div style="margin:0;padding:32px 12px;background:#071d38;font-family:Arial,sans-serif">
      <div style="max-width:600px;margin:0 auto;overflow:hidden;border-radius:20px;background:#ffffff">
        <div style="padding:26px 28px;background:#176b3a;color:#ffffff">
          <p style="margin:0 0 8px;font-size:12px;font-weight:700;letter-spacing:2px">BANANA PADEL</p>
          <h1 style="margin:0;font-size:25px;line-height:1.25">Un lot vient d’être remporté !</h1>
        </div>
        <div style="padding:26px 28px">
          <p style="margin:0 0 20px;color:#52677d;font-size:14px;line-height:1.6">Le tirage de la roue est terminé. Voici le récapitulatif du résultat :</p>
          <table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;border:1px solid #e5edf5;border-collapse:collapse;border-radius:12px">
            <tbody>${tableRows}
            </tbody>
          </table>
          <p style="margin:22px 0 0;color:#8392a3;font-size:12px">Message automatique envoyé par la roue Banana Padel.</p>
        </div>
      </div>
    </div>`;
}

function buildResultEmail(result) {
  return {
    from: "Banana_Stats@resend.dev",
    to: ["roc4invest@gmail.com"],
    subject: "🎉 Nouveau résultat de la roue — Banana Padel",
    html: buildResultEmailHtml(result),
  };
}

function readResendApiKey(workspaceDirectory = WORKSPACE_DIRECTORY) {
  const envPath = path.join(workspaceDirectory, ".env");
  let contents;
  try {
    contents = fs.readFileSync(envPath, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") {
      return "";
    }
    throw error;
  }

  contents = contents.replace(/^\uFEFF/u, "");
  const assignment = contents.match(
    /^[ \t]*(?:export[ \t]+)?RESEND_API_KEY[ \t]*=[ \t]*(.*?)[ \t]*$/mu,
  );
  if (!assignment) {
    return "";
  }

  const value = assignment[1].trim();
  const quotedValue = value.match(/^(['"])(.*?)\1(?:[ \t]+#.*)?$/u);
  if (quotedValue) {
    return quotedValue[2];
  }
  return value.replace(/[ \t]+#.*$/u, "").trim();
}

async function sendResultEmail(result) {
  const apiKey = process.env.RESEND_API_KEY?.trim() ||
    readResendApiKey();
  if (!apiKey) {
    throw new Error(
      "RESEND_API_KEY est absente de l’environnement et de .env.",
    );
  }

  const idempotencyKey = crypto
    .createHash("sha256")
    .update(`${result.reservationNumber}:${result.playedAt}`)
    .digest("hex");
  const response = await fetch("https://api.resend.com/emails", {
    method: "POST",
    signal: AbortSignal.timeout(15000),
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(buildResultEmail(result)),
  });

  if (!response.ok) {
    const details = await response.text();
    throw new Error(`Resend a répondu ${response.status}: ${details.slice(0, 500)}`);
  }
}

function createServer({
  dataDirectory = DATA_DIRECTORY,
  publicDirectory = PUBLIC_DIRECTORY,
  workspaceDirectory = WORKSPACE_DIRECTORY,
  sendPrizeEmail = sendResultEmail,
} = {}) {
  ensureJsonFile(path.join(dataDirectory, "reservations.json"));
  ensureJsonFile(path.join(dataDirectory, "results.json"));
  const prizes = buildPrizeSegments(dataDirectory);
  const sessions = new Map();
  const emailDeliveries = new Set();
  const staticFiles = new Map([
    ["/", [path.join(publicDirectory, "index.html"), "text/html; charset=utf-8"]],
    ["/app.js", [path.join(publicDirectory, "app.js"), "text/javascript; charset=utf-8"]],
    ["/styles.css", [path.join(publicDirectory, "styles.css"), "text/css; charset=utf-8"]],
    [
      "/assets/LogoBananaPadel.png",
      [
        path.join(workspaceDirectory, "assets", "images", "LogoBananaPadel.png"),
        "image/png",
      ],
    ],
    [
      "/fonts/JandaManateeSolid.ttf",
      [
        path.join(workspaceDirectory, "assets", "fonts", "JandaManateeSolid.ttf"),
        "font/ttf",
      ],
    ],
    [
      "/fonts/Montserrat-Regular.ttf",
      [
        path.join(workspaceDirectory, "assets", "fonts", "Montserrat-Regular.ttf"),
        "font/ttf",
      ],
    ],
    [
      "/fonts/Montserrat-SemiBold.ttf",
      [
        path.join(workspaceDirectory, "assets", "fonts", "Montserrat-SemiBold.ttf"),
        "font/ttf",
      ],
    ],
    [
      "/fonts/Montserrat-Bold.ttf",
      [
        path.join(workspaceDirectory, "assets", "fonts", "Montserrat-Bold.ttf"),
        "font/ttf",
      ],
    ],
  ]);

  function getSession(request) {
    const authorization = request.headers.authorization ?? "";
    const token = authorization.startsWith("Bearer ")
      ? authorization.slice("Bearer ".length)
      : "";
    const session = sessions.get(token);

    if (!session || session.expiresAt <= Date.now()) {
      sessions.delete(token);
      throw new HttpError(401, "Session expirée, reconnecte-toi.");
    }
    return session;
  }

  function getReservationResult(session) {
    const results = readArray(path.join(dataDirectory, "results.json"), "results.json");
    return findResult(results, session.reservationNumber);
  }

  function updateResultEmailStatus(result, status) {
    const resultsPath = path.join(dataDirectory, "results.json");
    const results = readArray(resultsPath, "results.json");
    const storedResult = findResult(results, result.reservationNumber);
    if (!storedResult) {
      throw new Error("Le résultat à notifier est introuvable.");
    }

    storedResult.emailStatus = status;
    if (status === "sent") {
      storedResult.emailSentAt = new Date().toISOString();
    } else {
      delete storedResult.emailSentAt;
    }
    writeJsonAtomically(resultsPath, results);
    Object.assign(result, storedResult);
  }

  async function deliverResultEmail(result) {
    const reservationKey = normalizeField(result.reservationNumber);
    if (emailDeliveries.has(reservationKey)) {
      throw new HttpError(409, "L’envoi de l’e-mail est déjà en cours.");
    }

    emailDeliveries.add(reservationKey);
    try {
      try {
        await sendPrizeEmail(result);
      } catch (error) {
        updateResultEmailStatus(result, "failed");
        console.error("Envoi du résultat par e-mail impossible :", error);
        throw new HttpError(
          502,
          "Le résultat est enregistré, mais l’e-mail n’a pas pu être envoyé. Clique sur « Renvoyer l’e-mail » pour réessayer.",
        );
      }
      updateResultEmailStatus(result, "sent");
    } finally {
      emailDeliveries.delete(reservationKey);
    }
  }

  async function handleApi(request, response, pathname) {
    if (request.method === "POST" && pathname === "/api/login") {
      const body = await readRequestJson(request);
      const reservationNumber = normalizeField(body.reservationNumber);
      const reservationName = normalizeField(body.reservationName);
      if (!reservationNumber || !reservationName) {
        throw new HttpError(400, "Renseigne le numéro et le nom de réservation.");
      }

      const reservations = readArray(
        path.join(dataDirectory, "reservations.json"),
        "reservations.json",
      );
      validateReservations(reservations);
      const reservation = reservations.find(
        (candidate) =>
          normalizeField(candidate.reservationNumber) === reservationNumber &&
          normalizeField(candidate.reservationName) === reservationName,
      );
      if (!reservation) {
        throw new HttpError(401, "Réservation introuvable. Vérifie les informations saisies.");
      }

      const token = crypto.randomBytes(32).toString("base64url");
      const session = {
        reservationNumber: reservation.reservationNumber.trim(),
        reservationName: reservation.reservationName.trim(),
        expiresAt: Date.now() + SESSION_LIFETIME_MS,
      };
      sessions.set(token, session);
      sendJson(response, 200, {
        token,
        reservation: {
          reservationNumber: session.reservationNumber,
          reservationName: session.reservationName,
        },
        prizes,
        result: getReservationResult(session),
      });
      return;
    }

    if (request.method === "GET" && pathname === "/api/session") {
      const session = getSession(request);
      sendJson(response, 200, {
        reservation: {
          reservationNumber: session.reservationNumber,
          reservationName: session.reservationName,
        },
        prizes,
        result: getReservationResult(session),
      });
      return;
    }

    if (request.method === "POST" && pathname === "/api/spin") {
      const session = getSession(request);
      const resultsPath = path.join(dataDirectory, "results.json");
      const results = readArray(resultsPath, "results.json");
      const previousResult = findResult(results, session.reservationNumber);
      if (previousResult) {
        sendJson(response, 409, {
          error: "Cette réservation a déjà joué.",
          result: previousResult,
        });
        return;
      }

      const segmentIndex = crypto.randomInt(prizes.length);
      const prize = prizes[segmentIndex];
      const result = {
        reservationNumber: session.reservationNumber,
        reservationName: session.reservationName,
        prizeId: prize.id,
        prizeTier: prize.tier,
        prizeLabel: prize.label,
        segmentIndex,
        playedAt: new Date().toISOString(),
        emailStatus: "pending",
      };
      results.push(result);
      writeJsonAtomically(resultsPath, results);
      sendJson(response, 200, { result });
      return;
    }

    if (request.method === "POST" && pathname === "/api/notify") {
      const session = getSession(request);
      const result = getReservationResult(session);
      if (!result) {
        throw new HttpError(409, "Aucun tirage n’est enregistré pour cette réservation.");
      }

      if (result.emailStatus === "sent") {
        sendJson(response, 200, { result });
        return;
      }

      try {
        await deliverResultEmail(result);
      } catch (error) {
        if (error instanceof HttpError && [409, 502].includes(error.status)) {
          sendJson(response, error.status, { error: error.message, result });
          return;
        }
        throw error;
      }
      sendJson(response, 200, { result });
      return;
    }

    sendJson(response, 404, { error: "Route introuvable." });
  }

  const server = http.createServer((request, response) => {
    response.setHeader("X-Content-Type-Options", "nosniff");
    response.setHeader("Referrer-Policy", "no-referrer");
    response.setHeader("X-Frame-Options", "DENY");
    response.setHeader(
      "Content-Security-Policy",
      "default-src 'self'; img-src 'self'; style-src 'self'; " +
        "script-src 'self'; font-src 'self'; connect-src 'self'; " +
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
    );

    let pathname;
    try {
      pathname = new URL(request.url, "http://localhost").pathname;
    } catch {
      sendJson(response, 400, { error: "Adresse invalide." });
      return;
    }

    if (pathname.startsWith("/api/")) {
      handleApi(request, response, pathname).catch((error) => {
        if (response.writableEnded) {
          return;
        }
        if (!(error instanceof HttpError)) {
          console.error("Erreur API roulette :", error);
        }
        const status = error instanceof HttpError ? error.status : 500;
        const message =
          error instanceof HttpError ? error.message : "Une erreur serveur est survenue.";
        sendJson(response, status, { error: message });
      });
      return;
    }

    if (request.method !== "GET" && request.method !== "HEAD") {
      sendJson(response, 405, { error: "Méthode non autorisée." });
      return;
    }

    const asset = staticFiles.get(pathname);
    if (!asset) {
      sendJson(response, 404, { error: "Page introuvable." });
      return;
    }

    fs.readFile(asset[0], (error, contents) => {
      if (error) {
        console.error("Lecture d'un fichier public impossible :", error);
        sendJson(response, 500, { error: "Impossible de charger la page." });
        return;
      }
      const cacheControl = [".html", ".css", ".js"].includes(
        path.extname(asset[0]).toLowerCase(),
      )
        ? "no-store"
        : "public, max-age=86400";
      response.writeHead(200, {
        "Cache-Control": cacheControl,
        "Content-Type": asset[1],
      });
      response.end(request.method === "HEAD" ? undefined : contents);
    });
  });

  return server;
}

if (require.main === module) {
  const port = Number(process.env.PORT ?? 3000);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("PORT doit être un numéro de port valide.");
  }

  createServer().listen(port, "0.0.0.0", () => {
    console.log(`Roulette prête sur http://localhost:${port}`);
  });
}

module.exports = {
  buildPrizeSegments,
  buildResultEmail,
  buildResultEmailHtml,
  createServer,
  normalizeField,
  readResendApiKey,
};
