// scene-setup.js
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";
import { MTLLoader } from "three/addons/loaders/MTLLoader.js";

export const POWER = 14;

const LIVE_TIMEOUT_MS = 750;
const DEFAULT_WS_PORT = 8765;
const MAX_VISUAL_VOLUME = 200;
const VOLUME_REFERENCE = 2000;
const VOLUME_RESPONSE = 8;
const DIRECTION_RESPONSE = 10;

function getDefaultWsUrl() {
  const protocol = window.location.protocol === "https:" ? "wss" : "ws";
  const host = window.location.hostname || "127.0.0.1";
  return `${protocol}://${host}:${DEFAULT_WS_PORT}`;
}

function createHud() {
  const el = document.createElement("div");
  el.style.position = "fixed";
  el.style.left = "12px";
  el.style.bottom = "12px";
  el.style.zIndex = "10";
  el.style.padding = "8px 10px";
  el.style.borderRadius = "6px";
  el.style.background = "rgba(0, 0, 0, 0.62)";
  el.style.color = "#e8fff8";
  el.style.fontFamily = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";
  el.style.fontSize = "12px";
  el.style.lineHeight = "1.35";
  el.style.pointerEvents = "none";
  el.textContent = "SIM waiting";
  return el;
}

function finiteNumber(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

function smoothAlpha(response, dt) {
  return 1 - Math.exp(-response * dt);
}

function shapeVisualVolume(volume) {
  const safeVolume = Math.max(0, finiteNumber(volume, 0));
  const compressed = Math.log1p(safeVolume) / Math.log1p(VOLUME_REFERENCE);
  return THREE.MathUtils.clamp(compressed * MAX_VISUAL_VOLUME, 0, MAX_VISUAL_VOLUME);
}

function normalizeFrame(frame) {
  if (!frame || typeof frame !== "object") {
    return null;
  }

  let x = Number(frame.x);
  let y = Number(frame.y);
  let z = Number(frame.z ?? 0);
  const azimuth = Number(frame.azimuth_degrees ?? frame.azimuthDegrees);

  if ((!Number.isFinite(x) || !Number.isFinite(y)) && Number.isFinite(azimuth)) {
    const radians = THREE.MathUtils.degToRad(azimuth);
    x = Math.sin(radians);
    y = Math.cos(radians);
  }

  if (!Number.isFinite(x) || !Number.isFinite(y)) {
    return null;
  }

  if (!Number.isFinite(z)) {
    z = 0;
  }

  const volume = finiteNumber(frame.volume, 0);
  const sceneX = x;
  const sceneY = z;
  const sceneZ = y;

  return {
    x: sceneX,
    y: sceneY,
    z: sceneZ,
    micX: x,
    micY: y,
    micZ: z,
    volume,
    rawVolume: finiteNumber(frame.rawVolume ?? frame.raw_volume ?? volume, volume),
    azimuth_degrees: Number.isFinite(azimuth) ? azimuth : undefined,
    elevation_degrees: Number.isFinite(Number(frame.elevation_degrees))
      ? Number(frame.elevation_degrees)
      : undefined,
    speech: Boolean(frame.speech ?? true),
    source: frame.source || "live",
    timestamp: frame.timestamp,
  };
}

function connectDoaWebSocket(doaState, wsUrl) {
  if (!("WebSocket" in window)) {
    return;
  }

  let retryTimer = null;

  const connect = () => {
    const socket = new WebSocket(wsUrl);

    socket.addEventListener("open", () => {
      doaState.connected = true;
      doaState.wsUrl = wsUrl;
    });

    socket.addEventListener("message", (event) => {
      try {
        const frame = JSON.parse(event.data);
        if (!frame || typeof frame !== "object") {
          return;
        }
        doaState.liveFrame = frame;
        doaState.lastLiveAt = performance.now();
      } catch (error) {
        console.warn("Ignoring invalid DoA frame", error);
      }
    });

    socket.addEventListener("close", () => {
      doaState.connected = false;
      retryTimer = window.setTimeout(connect, 1000);
    });

    socket.addEventListener("error", () => {
      socket.close();
    });
  };

  connect();

  window.addEventListener("beforeunload", () => {
    if (retryTimer !== null) {
      window.clearTimeout(retryTimer);
    }
  });
}

export function createSceneSetup({
  cameraZ = 1,
  mount = document.body,
  enableLive = true,
  showHud = true,
  wsUrl = getDefaultWsUrl(),
} = {}) {
  const scene = new THREE.Scene();

  const camera = new THREE.PerspectiveCamera(
    75,
    window.innerWidth / window.innerHeight,
    0.1,
    1000
  );
  camera.position.z = cameraZ;

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setSize(window.innerWidth, window.innerHeight);
  mount.appendChild(renderer.domElement);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.1;
  controls.enableZoom = false;

  const light = new THREE.DirectionalLight(0xffffff, 5);
  light.position.set(1, 4, 2);
  scene.add(light);

  const backLight = new THREE.DirectionalLight(0xffffff, 2);
  backLight.position.set(-1, 1, -2);
  scene.add(backLight);

  const ambiLight = new THREE.AmbientLight(0xffffff, 0.1);
  scene.add(ambiLight);

  const objLoader = new OBJLoader();
  const mtlLoader = new MTLLoader();

  mtlLoader.load("/speaker.mtl", (materials) => {
    materials.preload();
    objLoader.setMaterials(materials);

    objLoader.load("/speaker.obj", (root) => {
      root.scale.set(5,5,5);
      scene.add(root);
    });
  });

  const doaState = {
    data: [],
    clock: new THREE.Clock(),
    stepTime: 0.1,
    direction: new THREE.Vector3(0, 1, 0),
    currentFrame: null,
    liveFrame: null,
    lastLiveAt: 0,
    lastUpdateAt: 0,
    smoothedVolume: 0,
    liveTimeout: LIVE_TIMEOUT_MS,
    connected: false,
    wsUrl,
    hud: showHud ? createHud() : null,
  };

  if (doaState.hud) {
    mount.appendChild(doaState.hud);
  }

  fetch("./doa_xyz_frames.jsonl")
    .then((res) => res.text())
    .then((text) => {
      doaState.data = text
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line.length > 0)
        .map((line) => JSON.parse(line));
    })
    .catch((error) => {
      console.warn("Could not load simulated DoA frames", error);
    });

  if (enableLive) {
    connectDoaWebSocket(doaState, wsUrl);
  }

  window.addEventListener("resize", () => {
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(window.innerWidth, window.innerHeight);
  });

  return { scene, camera, renderer, controls, doaState };
}

function lerp(a, b, t) {
  return a + (b - a) * t;
}

export function linInt(a, b, t) {
  return {
    x: lerp(a.x, b.x, t),
    y: lerp(a.y, b.y, t),
    z: lerp(a.z, b.z, t),
    volume: lerp(a.volume, b.volume, t),
  };
}

export function getCurrentDoaFrame(doaState) {
  const now = performance.now();
  const hasLiveFrame =
    doaState.liveFrame && now - doaState.lastLiveAt <= doaState.liveTimeout;

  if (hasLiveFrame) {
    return doaState.liveFrame;
  }

  if (doaState.data.length === 0) {
    return null;
  }

  const elapsed = doaState.clock.getElapsedTime();
  const frame = elapsed / doaState.stepTime;
  const indexA = Math.floor(frame) % doaState.data.length;
  const indexB = (indexA + 1) % doaState.data.length;
  const t = frame % 1;

  return {
    ...linInt(doaState.data[indexA], doaState.data[indexB], t),
    source: "sim",
    speech: true,
  };
}

function azimuthFromFrame(frame) {
  if (Number.isFinite(frame.azimuth_degrees)) {
    return frame.azimuth_degrees;
  }
  const micX = finiteNumber(frame.micX, frame.x);
  const micY = finiteNumber(frame.micY, frame.z);
  return (THREE.MathUtils.radToDeg(Math.atan2(micX, micY)) + 360) % 360;
}

function updateHud(doaState, frame) {
  if (!doaState.hud) {
    return;
  }

  const mode = frame.source === "sim" ? "SIM" : "LIVE";
  const azimuth = azimuthFromFrame(frame).toFixed(0).padStart(3, " ");
  const elevation = Number.isFinite(frame.elevation_degrees)
    ? `  EL ${frame.elevation_degrees.toFixed(0).padStart(2, " ")} deg`
    : "";
  const volume = finiteNumber(frame.volume, 0).toFixed(1);
  const rawVolume = finiteNumber(frame.rawVolume, frame.volume).toFixed(1);
  const speech = frame.speech ? "speech" : "quiet";
  doaState.hud.textContent = `${mode}  DOA ${azimuth} deg${elevation}  volume ${volume}  raw ${rawVolume}  ${speech}`;
}

export function updateDoaState(doaState) {
  const frame = getCurrentDoaFrame(doaState);
  if (!frame) {
    return null;
  }

  const normalized = normalizeFrame(frame);
  if (!normalized) {
    return null;
  }

  const now = performance.now();
  const dt = doaState.lastUpdateAt > 0 ? Math.min((now - doaState.lastUpdateAt) / 1000, 0.25) : 1 / 60;
  doaState.lastUpdateAt = now;

  const targetVolume = shapeVisualVolume(normalized.volume);
  const volumeAlpha = smoothAlpha(VOLUME_RESPONSE, dt);
  doaState.smoothedVolume += (targetVolume - doaState.smoothedVolume) * volumeAlpha;

  const lengthSq =
    normalized.x * normalized.x + normalized.y * normalized.y + normalized.z * normalized.z;

  if (lengthSq > 0) {
    const directionAlpha = smoothAlpha(DIRECTION_RESPONSE, dt);
    const targetDirection = new THREE.Vector3(normalized.x, normalized.y, normalized.z).normalize();
    doaState.direction.lerp(targetDirection, directionAlpha).normalize();
  }

  normalized.rawVolume = finiteNumber(normalized.rawVolume, normalized.volume);
  normalized.volume = doaState.smoothedVolume;
  doaState.currentFrame = normalized;
  updateHud(doaState, normalized);
  return normalized;
}
