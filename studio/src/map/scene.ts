// A detector in 3D: it appears along the beam, sways to show where it is cut open, leans towards the
// pointer and turns when it is dragged. It draws only while it is seen and something moves. After the
// detector gallery of nodehammer (https://github.com/paulgessinger/nodehammer).

import {
  AmbientLight,
  Box3,
  DirectionalLight,
  Group,
  HemisphereLight,
  type Material,
  Mesh,
  MeshStandardMaterial,
  PerspectiveCamera,
  Scene,
  Sphere,
  WebGLRenderer,
} from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

const YAW = 0.86; // radians: into the quarter that is cut out
const PITCH = 0.36;
const REVEAL = 1100; // ms

/** The bytes of a data URL. The page's policy lets nothing be fetched, not even that. */
function bytesOf(url: string): ArrayBuffer {
  const text = atob(url.slice(url.indexOf(",") + 1));
  const bytes = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i);
  return bytes.buffer;
}

/** The material, drawn only up to `along.value` of the beam, with a light edge there. */
function revealed(material: MeshStandardMaterial, along: { value: number }) {
  material.flatShading = true;
  material.onBeforeCompile = (shader) => {
    shader.uniforms.along = along;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying float beam;")
      .replace(
        "#include <project_vertex>",
        "#include <project_vertex>\nbeam = (modelMatrix * vec4(transformed, 1.0)).z;",
      );
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying float beam;\nuniform float along;")
      .replace(
        "#include <clipping_planes_fragment>",
        "#include <clipping_planes_fragment>\nif (beam > along) discard;",
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        totalEmissiveRadiance += vec3(0.5, 0.75, 1.0) * exp(-pow((beam - along) * 4.0, 2.0));`,
      );
  };
}

/** Shows the model `url` in `canvas` until the function it gives is called; `onLost` if the browser
 * takes the canvas away before. It fails where the browser has no WebGL. */
export async function show(
  canvas: HTMLCanvasElement,
  url: string,
  onLost: () => void,
): Promise<() => void> {
  const options = { alpha: true, antialias: true };
  const context = canvas.getContext("webgl2", options) as WebGL2RenderingContext | null; // three.js would report an error
  if (!context) throw new Error("no WebGL");
  const { scene: model } = await new GLTFLoader().parseAsync(bytesOf(url), "");
  const renderer = new WebGLRenderer({ canvas, context, ...options });
  // sharp on a map that is zoomed in
  renderer.setPixelRatio(Math.min(window.devicePixelRatio * 1.5, 3));

  const along = { value: Number.POSITIVE_INFINITY };
  const materials = new Set<Material>();
  model.traverse((part) => {
    if (!(part instanceof Mesh) || !(part.material instanceof MeshStandardMaterial)) return;
    revealed(part.material, along);
    materials.add(part.material);
  });

  const scene = new Scene();
  const body = new Group();
  body.add(model);
  const key = new DirectionalLight(0xffffff, 2.3);
  key.position.set(4, 6, 5);
  const fill = new DirectionalLight(0xdfe9ff, 0.9);
  fill.position.set(5, 1, -4);
  scene.add(
    body,
    key,
    fill,
    new HemisphereLight(0xffffff, 0x8090a8, 1.3),
    new AmbientLight(0xffffff, 0.35),
  );
  const box = new Box3().setFromObject(model);
  const { radius } = box.getBoundingSphere(new Sphere());
  const camera = new PerspectiveCamera(28, 1, radius / 50, radius * 20);
  const distance = (radius / Math.sin((camera.fov * Math.PI) / 360)) * 0.86;

  const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  const born = performance.now();
  let turned = { yaw: 0, pitch: 0 }; // by dragging
  let lean = { x: 0, y: 0 }; // where the pointer is, from -1 to 1
  const eased = { x: 0, y: 0 };
  let held: { x: number; y: number; id: number } | null = null;
  let hasMoved = false;
  let swayed = 0; // ms of swaying, which rests while the detector is held
  let last = born;
  let frame = 0;
  let isSeen = false;
  let slow = 0; // frames in a row that came late
  const rests = () => calm.matches || slow > 8; // a computer that draws slowly has better things to do

  function draw(now: number) {
    frame = 0;
    const passed = Math.min(now - last, 100);
    last = now;
    if (!rests()) {
      slow = passed > 40 ? slow + 1 : 0;
      if (!held) swayed += passed;
    }
    const share = rests() ? 1 : Math.min((now - born) / REVEAL, 1);
    along.value =
      share < 1
        ? box.min.z + (box.max.z - box.min.z) * (1 - (1 - share) ** 3)
        : Number.POSITIVE_INFINITY;
    const step = rests() ? 1 : 1 - Math.exp(-passed / 140);
    eased.x += (lean.x - eased.x) * step;
    eased.y += (lean.y - eased.y) * step;
    const yaw = YAW + 0.3 * Math.sin(swayed / 2600) + 0.3 * eased.x + turned.yaw;
    const pitch = Math.max(-1.45, Math.min(1.45, PITCH + 0.2 * eased.y + turned.pitch));
    camera.position.set(
      distance * Math.cos(pitch) * Math.sin(yaw),
      distance * Math.sin(pitch),
      distance * Math.cos(pitch) * Math.cos(yaw),
    );
    camera.lookAt(0, 0, 0);
    const { clientWidth: w, clientHeight: h } = canvas;
    const ratio = renderer.getPixelRatio();
    if (w && h) {
      if (canvas.width !== Math.floor(w * ratio) || canvas.height !== Math.floor(h * ratio))
        renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.render(scene, camera);
    }
    canvas.dataset.yaw = yaw.toFixed(2);
    if (!rests()) ask();
  }
  function ask() {
    if (!frame && isSeen) frame = requestAnimationFrame(draw);
  }

  const stop = new AbortController();
  const on = <K extends keyof HTMLElementEventMap>(
    type: K,
    react: (event: HTMLElementEventMap[K]) => void,
    capture = false,
  ) => canvas.addEventListener(type, react, { signal: stop.signal, capture });
  on("pointerdown", (event) => {
    if (event.button !== 0) return;
    held = { x: event.clientX, y: event.clientY, id: event.pointerId };
    hasMoved = false;
  });
  on("pointermove", (event) => {
    if (held?.id === event.pointerId) {
      const [dx, dy] = [event.clientX - held.x, event.clientY - held.y];
      if (!hasMoved && Math.hypot(dx, dy) < 4) return; // a click
      if (!hasMoved) canvas.setPointerCapture(event.pointerId);
      hasMoved = true;
      turned = {
        yaw: turned.yaw - dx * 0.012,
        pitch: Math.max(-1.45 - PITCH, Math.min(1.45 - PITCH, turned.pitch + dy * 0.012)),
      };
      held = { x: event.clientX, y: event.clientY, id: event.pointerId };
    } else {
      const at = canvas.getBoundingClientRect();
      lean = {
        x: ((event.clientX - at.left) / at.width) * 2 - 1,
        y: ((event.clientY - at.top) / at.height) * 2 - 1,
      };
    }
    ask();
  });
  const release = () => {
    held = null;
  };
  on("pointerup", release);
  on("pointercancel", release);
  on("pointerleave", () => {
    if (held && hasMoved) return; // captured
    held = null;
    lean = { x: 0, y: 0 };
    ask();
  });
  // the end of a turn is no click on the card
  on("click", (event) => {
    if (hasMoved) event.stopPropagation();
    hasMoved = false;
  });

  canvas.addEventListener(
    "webglcontextlost",
    () => {
      end();
      onLost();
    },
    { signal: stop.signal },
  );

  const seen = new IntersectionObserver(([entry]) => {
    isSeen = entry?.isIntersecting ?? false;
    last = performance.now();
    ask();
  });
  seen.observe(canvas);
  const sized = new ResizeObserver(ask);
  sized.observe(canvas);
  calm.addEventListener("change", ask, { signal: stop.signal });

  function end() {
    if (stop.signal.aborted) return;
    stop.abort();
    seen.disconnect();
    sized.disconnect();
    cancelAnimationFrame(frame);
    isSeen = false;
    model.traverse((part) => {
      if (part instanceof Mesh) part.geometry.dispose();
    });
    for (const material of materials) material.dispose();
    renderer.dispose();
    renderer.forceContextLoss(); // a browser has few of them, and frees them late
  }
  return end;
}
