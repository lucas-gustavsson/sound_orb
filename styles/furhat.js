import * as THREE from "three";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";
import { MTLLoader } from "three/addons/loaders/MTLLoader.js";

function disposeObject(root) {
  root.traverse((child) => {
    if (child.geometry) {
      child.geometry.dispose();
    }

    if (Array.isArray(child.material)) {
      child.material.forEach((material) => material.dispose());
    } else if (child.material) {
      child.material.dispose();
    }
  });
}

export function createFurhatStyle({ scene, doaState }) {
  const group = new THREE.Group();
  scene.add(group);

  const loader = new OBJLoader();
  const materialLoader = new MTLLoader();
  let furhat = null;
  let disposed = false;

  materialLoader.load("/furhat.mtl", (materials) => {
    if (disposed) {
      return;
    }

    materials.preload();
    loader.setMaterials(materials);

    loader.load("/furhat.obj", (object) => {
      if (disposed) {
        disposeObject(object);
        return;
      }

      furhat = object;
      furhat.scale.set(1, 1, 1);
      group.add(furhat);
    });
  });

  return {
    update(frame) {
      if (!furhat) {
        return;
      }

      furhat.position.y = frame.volume / 1000 - 0.1;
      furhat.rotation.y = Math.atan2(doaState.direction.x, doaState.direction.z);
    },
    dispose() {
      disposed = true;
      scene.remove(group);
      disposeObject(group);
      group.clear();
    },
  };
}
