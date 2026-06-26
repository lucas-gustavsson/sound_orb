import { createSceneSetup, updateDoaState } from "./sceneSetup.js";
import { createArrowStyle } from "./styles/arrow.js";
import { createFacesStyle } from "./styles/faces.js";
import { createFurhatStyle } from "./styles/furhat.js";
import { createWireframeStyle } from "./styles/wireframe.js";

const STYLE_OPTIONS = [
  { id: "wireframe", label: "Wireframe", create: createWireframeStyle },
  { id: "faces", label: "Faces", create: createFacesStyle },
  { id: "arrow", label: "Arrow", create: createArrowStyle },
  { id: "furhat", label: "Furhat", create: createFurhatStyle },
];

const setup = createSceneSetup();
let activeStyle = null;
let activeStyleId = "";

function createStyleSelect() {
  const select = document.createElement("select");
  select.setAttribute("aria-label", "Visualization style");

  for (const option of STYLE_OPTIONS) {
    const el = document.createElement("option");
    el.value = option.id;
    el.textContent = option.label;
    select.appendChild(el);
  }

  Object.assign(select.style, {
    position: "fixed",
    top: "12px",
    right: "12px",
    zIndex: "20",
    height: "32px",
    padding: "0 32px 0 10px",
    borderRadius: "6px",
    border: "1px solid rgba(255, 255, 255, 0.28)",
    background: "rgba(0, 0, 0, 0.68)",
    color: "#e8fff8",
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
    fontSize: "12px",
    outline: "none",
  });

  document.body.appendChild(select);
  return select;
}

function getInitialStyleId() {
  const params = new URLSearchParams(window.location.search);
  const fromUrl = params.get("style");
  const saved = window.localStorage.getItem("sound-orb-style");
  const candidate = fromUrl || saved || "wireframe";
  return STYLE_OPTIONS.some((option) => option.id === candidate) ? candidate : "wireframe";
}

function setActiveStyle(id) {
  const option = STYLE_OPTIONS.find((item) => item.id === id) || STYLE_OPTIONS[0];
  if (activeStyleId === option.id) {
    return;
  }

  if (activeStyle && typeof activeStyle.dispose === "function") {
    activeStyle.dispose();
  }

  activeStyle = option.create(setup);
  activeStyleId = option.id;
  styleSelect.value = option.id;
  window.localStorage.setItem("sound-orb-style", option.id);
}

const styleSelect = createStyleSelect();
styleSelect.addEventListener("change", () => setActiveStyle(styleSelect.value));
setActiveStyle(getInitialStyleId());

function animate() {
  requestAnimationFrame(animate);

  const frame = updateDoaState(setup.doaState);
  if (frame && activeStyle && typeof activeStyle.update === "function") {
    activeStyle.update(frame);
  }

  setup.controls.update();
  setup.renderer.render(setup.scene, setup.camera);
}

animate();
