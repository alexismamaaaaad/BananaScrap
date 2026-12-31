const TIER_STYLE = {
  big: { color: "#176b3a" },
  medium: { color: "#3989df" },
  small: { color: "#ffd430" },
};

const loginPanel = document.querySelector("#login-panel");
const gamePanel = document.querySelector("#game-panel");
const loginForm = document.querySelector("#login-form");
const loginMessage = document.querySelector("#login-message");
const gameMessage = document.querySelector("#game-message");
const spinButton = document.querySelector("#spin-button");
const logoutButton = document.querySelector("#logout-button");
const wheelCanvas = document.querySelector("#wheel-canvas");
const wheelContext = wheelCanvas.getContext("2d");
const resultBox = document.querySelector("#result-box");
const prizeDialog = document.querySelector("#prize-dialog");
const confettiLayer = document.querySelector("#confetti-layer");
const tokenStorageKey = "banana-padel-roulette-token";

let sessionToken = null;
let prizeSegments = [];
let currentResult = null;
let currentRotation = 0;
let isSpinning = false;

async function requestJson(url, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (sessionToken) {
    headers.set("Authorization", `Bearer ${sessionToken}`);
  }

  const response = await fetch(url, { ...options, headers });
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || "La requête a échoué.");
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

function drawWheel(rotation = currentRotation) {
  if (!prizeSegments.length) {
    return;
  }

  const bounds = wheelCanvas.getBoundingClientRect();
  const size = Math.max(1, Math.min(bounds.width, bounds.height));
  const pixelRatio = window.devicePixelRatio || 1;
  wheelCanvas.width = Math.round(size * pixelRatio);
  wheelCanvas.height = Math.round(size * pixelRatio);

  wheelContext.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
  wheelContext.clearRect(0, 0, size, size);
  wheelContext.save();
  wheelContext.translate(size / 2, size / 2);
  wheelContext.rotate(rotation);

  const radius = size / 2 - 3;
  const step = (Math.PI * 2) / prizeSegments.length;

  prizeSegments.forEach((prize, index) => {
    const start = -Math.PI / 2 + index * step;
    const end = start + step;
    const style = TIER_STYLE[prize.tier];

    wheelContext.beginPath();
    wheelContext.moveTo(0, 0);
    wheelContext.arc(0, 0, radius, start, end);
    wheelContext.closePath();
    wheelContext.fillStyle = style.color;
    wheelContext.fill();
    wheelContext.strokeStyle = "#ffffff";
    wheelContext.lineWidth = Math.max(0.7, size * 0.002);
    wheelContext.stroke();
  });

  wheelContext.restore();
}

function rotateToSegment(segmentIndex, animated) {
  const segmentSize = (Math.PI * 2) / prizeSegments.length;
  const desiredRotation = -((segmentIndex + 0.5) * segmentSize);
  const fullTurn = Math.PI * 2;
  const currentModulo = ((currentRotation % fullTurn) + fullTurn) % fullTurn;
  const desiredModulo = ((desiredRotation % fullTurn) + fullTurn) % fullTurn;
  const adjustment = (desiredModulo - currentModulo + fullTurn) % fullTurn;
  const targetRotation = currentRotation + adjustment + fullTurn * 7;

  if (!animated) {
    currentRotation = desiredRotation;
    drawWheel();
    return Promise.resolve();
  }

  isSpinning = true;
  spinButton.disabled = true;
  const startRotation = currentRotation;
  const rotationDistance = targetRotation - startRotation;
  const startTime = performance.now();
  const duration = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ? 500
    : 5200;

  return new Promise((resolve) => {
    function animate(now) {
      const progress = Math.min(1, (now - startTime) / duration);
      const eased = 1 - (1 - progress) ** 4;
      currentRotation = startRotation + rotationDistance * eased;
      drawWheel();

      if (progress < 1) {
        window.requestAnimationFrame(animate);
        return;
      }

      currentRotation = targetRotation;
      drawWheel();
      isSpinning = false;
      resolve();
    }

    window.requestAnimationFrame(animate);
  });
}

function showResult(result, celebrate = false) {
  currentResult = result;
  const prize = prizeSegments[result.segmentIndex];
  if (!prize || prize.id !== result.prizeId) {
    gameMessage.textContent =
      "Le résultat est enregistré, mais la configuration de la roue a changé. Contacte l’organisateur.";
    return;
  }

  document.querySelector("#result-kicker").textContent =
    result.prizeTier === "big" ? "Gros lot gagné !" : "Ton résultat";
  document.querySelector("#result-label").textContent = result.prizeLabel;
  document.querySelector("#result-date").textContent =
    `Enregistré le ${new Date(result.playedAt).toLocaleString("fr-FR")}`;
  resultBox.classList.remove("is-hidden");
  const canRetryEmail = ["failed", "pending"].includes(result.emailStatus);
  spinButton.disabled = !canRetryEmail;
  spinButton.querySelector(".button-label").textContent = canRetryEmail
    ? "Renvoyer l’e-mail"
    : "Tour déjà joué";
  gameMessage.textContent = canRetryEmail
    ? "Le lot est enregistré, mais l’e-mail n’a pas encore été confirmé. Tu peux relancer l’envoi."
    : result.emailStatus === "sent"
      ? "Le résultat a aussi été envoyé à l’organisateur."
      : "";

  if (celebrate) {
    showPrizeDialog(result);
  }
}

function showPrizeDialog(result) {
  const isBigPrize = result.prizeTier === "big";
  prizeDialog.classList.remove("prize-big", "prize-medium", "prize-small");
  prizeDialog.classList.add(`prize-${result.prizeTier}`);
  document.querySelector("#dialog-kicker").textContent = isBigPrize
    ? "LE GROS LOT"
    : result.prizeTier === "medium"
      ? "JOLI LOT"
      : "LOT GAGNÉ";
  document.querySelector("#prize-dialog-title").textContent = isBigPrize
    ? "Incroyable !"
    : "Félicitations !";
  document.querySelector("#dialog-description").textContent = isBigPrize
    ? "La chance t’a souri : tu remportes le grand lot Banana Padel."
    : "La roue a parlé… voici le cadeau que tu remportes.";
  document.querySelector("#dialog-prize-label").textContent = result.prizeLabel;

  confettiLayer.replaceChildren();
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reducedMotion) {
    const colors = isBigPrize
      ? ["#176b3a", "#ffd430", "#ffffff", "#1769c2"]
      : ["#176b3a", "#ffd430", "#ffffff", "#3989df"];
    for (let index = 0; index < 48; index += 1) {
      const piece = document.createElement("span");
      piece.className = "confetti-piece";
      piece.style.setProperty("--confetti-x", `${Math.random() * 100}%`);
      piece.style.setProperty("--confetti-drift", `${Math.random() * 150 - 75}px`);
      piece.style.setProperty("--confetti-delay", `${Math.random() * 0.6}s`);
      piece.style.setProperty("--confetti-duration", `${2.3 + Math.random() * 1.7}s`);
      piece.style.setProperty(
        "--confetti-color",
        colors[Math.floor(Math.random() * colors.length)],
      );
      piece.addEventListener("animationend", () => piece.remove(), { once: true });
      confettiLayer.append(piece);
    }
  }

  if (!prizeDialog.open) {
    prizeDialog.showModal();
  }
}

function closePrizeDialog() {
  if (prizeDialog.open) {
    prizeDialog.close();
  }
}

async function activateSession(session) {
  prizeSegments = session.prizes;
  sessionToken = session.token || sessionToken;
  if (sessionToken) {
    sessionStorage.setItem(tokenStorageKey, sessionToken);
  }

  document.querySelector("#player-badge").textContent =
    session.reservation.reservationName;
  document.querySelector("#reservation-display").textContent =
    session.reservation.reservationNumber;
  currentResult = session.result;

  loginPanel.classList.add("is-hidden");
  gamePanel.classList.remove("is-hidden");
  logoutButton.classList.remove("is-hidden");
  gameMessage.textContent = "";
  resultBox.classList.add("is-hidden");
  spinButton.disabled =
    Boolean(session.result) &&
    !["failed", "pending"].includes(session.result.emailStatus);
  spinButton.querySelector(".button-label").textContent = session.result
    ? ["failed", "pending"].includes(session.result.emailStatus)
      ? "Renvoyer l’e-mail"
      : "Tour déjà joué"
    : "Faire tourner la roue";

  drawWheel();
  if (session.result) {
    await rotateToSegment(session.result.segmentIndex, false);
    showResult(session.result);
  }
}

function returnToLogin() {
  closePrizeDialog();
  sessionToken = null;
  prizeSegments = [];
  currentResult = null;
  sessionStorage.removeItem(tokenStorageKey);
  gamePanel.classList.add("is-hidden");
  loginPanel.classList.remove("is-hidden");
  logoutButton.classList.add("is-hidden");
  resultBox.classList.add("is-hidden");
  gameMessage.textContent = "";
  loginForm.reset();
}

function setEmailSending() {
  spinButton.disabled = true;
  spinButton.querySelector(".button-label").textContent = "Envoi de l’e-mail…";
  gameMessage.textContent = "Le tirage est enregistré. Envoi du résultat à l’organisateur…";
}

async function notifyResultEmail(result) {
  setEmailSending();
  try {
    const response = await requestJson("/api/notify", { method: "POST" });
    showResult(response.result);
  } catch (error) {
    showResult(error.payload?.result || { ...result, emailStatus: "failed" });
    gameMessage.textContent = error.message;
  }
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitButton = loginForm.querySelector("button[type='submit']");
  const formData = new FormData(loginForm);
  loginMessage.textContent = "";
  submitButton.disabled = true;

  try {
    const session = await requestJson("/api/login", {
      method: "POST",
      body: JSON.stringify({
        reservationNumber: formData.get("reservationNumber"),
        reservationName: formData.get("reservationName"),
      }),
    });
    sessionToken = session.token;
    await activateSession(session);
  } catch (error) {
    loginMessage.textContent = error.message;
  } finally {
    submitButton.disabled = false;
  }
});

spinButton.addEventListener("click", async () => {
  if (isSpinning || spinButton.disabled) {
    return;
  }

  if (currentResult) {
    await notifyResultEmail(currentResult);
    return;
  }

  gameMessage.textContent = "";
  resultBox.classList.add("is-hidden");
  spinButton.disabled = true;
  spinButton.querySelector(".button-label").textContent = "La roue tourne…";

  try {
    const response = await requestJson("/api/spin", {
      method: "POST",
      body: JSON.stringify({}),
    });
    const notificationPromise = requestJson("/api/notify", { method: "POST" }).then(
      (notification) => ({ notification }),
      (error) => ({ error }),
    );
    await rotateToSegment(response.result.segmentIndex, true);
    showResult(response.result, true);
    setEmailSending();
    const notificationOutcome = await notificationPromise;
    if (notificationOutcome.notification) {
      showResult(notificationOutcome.notification.result);
    } else {
      const error = notificationOutcome.error;
      showResult(
        error.payload?.result || { ...response.result, emailStatus: "failed" },
      );
      gameMessage.textContent = error.message;
    }
  } catch (error) {
    if (error.status === 409 && error.payload?.result) {
      await rotateToSegment(error.payload.result.segmentIndex, false);
      showResult(error.payload.result);
      return;
    }

    gameMessage.textContent = error.message;
    spinButton.disabled = false;
    spinButton.querySelector(".button-label").textContent = "Réessayer";
  }
});

logoutButton.addEventListener("click", returnToLogin);
document.querySelector("#dialog-close-icon").addEventListener("click", closePrizeDialog);
document.querySelector("#dialog-confirm").addEventListener("click", closePrizeDialog);
prizeDialog.addEventListener("click", (event) => {
  if (event.target === prizeDialog) {
    closePrizeDialog();
  }
});
prizeDialog.addEventListener("close", () => confettiLayer.replaceChildren());

window.addEventListener("resize", () => {
  if (!gamePanel.classList.contains("is-hidden") && !isSpinning) {
    drawWheel();
  }
});

async function restoreSession() {
  const savedToken = sessionStorage.getItem(tokenStorageKey);
  if (!savedToken) {
    return;
  }

  sessionToken = savedToken;
  try {
    const session = await requestJson("/api/session");
    await activateSession(session);
  } catch (error) {
    returnToLogin();
    if (error.status !== 401) {
      loginMessage.textContent = error.message;
    }
  }
}

drawWheel();
restoreSession();
