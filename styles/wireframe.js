import * as THREE from "three";

import { POWER } from "../sceneSetup.js";

const meshColor = 0xa51aeb;
const edgeColor = 0x1aebc8;

export function createWireframeStyle({ scene, doaState }) {
  const geometry = new THREE.IcosahedronGeometry(0.4, 3);
  const pos = geometry.attributes.position;
  const basePositions = pos.array.slice();

  const material = new THREE.MeshPhongMaterial({
    color: meshColor,
    opacity: 0.2,
    transparent: true,
    side: THREE.DoubleSide,
    depthWrite: false,
  });

  const mesh = new THREE.Mesh(geometry, material);
  scene.add(mesh);

  const lineMaterial = new THREE.MeshPhongMaterial({
    color: edgeColor,
    wireframe: true,
    opacity: 0.5,
    transparent: true,
  });
  const edgeLines = new THREE.Mesh(geometry, lineMaterial);
  mesh.add(edgeLines);

  const v = new THREE.Vector3();
  const n = new THREE.Vector3();

  function spikeTowards(dir, strength) {
    for (let i = 0; i < pos.count; i++) {
      const ix = i * 3;
      v.set(basePositions[ix], basePositions[ix + 1], basePositions[ix + 2]);
      n.copy(v).normalize();

      const weight = Math.pow(Math.max(0, n.dot(dir)), POWER);
      v.addScaledVector(n, weight * strength);
      pos.setXYZ(i, v.x, v.y, v.z);
    }

    pos.needsUpdate = true;
    geometry.computeVertexNormals();
  }

  return {
    update(frame) {
      spikeTowards(doaState.direction, frame.volume / 1000);
    },
    dispose() {
      scene.remove(mesh);
      geometry.dispose();
      material.dispose();
      lineMaterial.dispose();
    },
  };
}
