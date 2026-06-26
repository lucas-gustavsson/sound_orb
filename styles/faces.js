import * as THREE from "three";

import { POWER } from "../sceneSetup.js";

const meshColor = 0x550044;
const edgeColor = 0x00ffaa;

export function createFacesStyle({ scene, doaState }) {
  const geometry = new THREE.IcosahedronGeometry(0.34, 3).toNonIndexed();
  const pos = geometry.attributes.position;
  const basePositions = pos.array.slice();

  const material = new THREE.MeshPhongMaterial({
    color: meshColor,
    opacity: 0.3,
    transparent: true,
    side: THREE.DoubleSide,
    depthWrite: false,
  });

  const mesh = new THREE.Mesh(geometry, material);
  scene.add(mesh);

  const lineMaterial = new THREE.MeshPhongMaterial({
    color: edgeColor,
    wireframe: true,
    opacity: 0.6,
    transparent: true,
  });
  const edgeLines = new THREE.Mesh(geometry, lineMaterial);
  mesh.add(edgeLines);

  const v = new THREE.Vector3();
  const n = new THREE.Vector3();
  const tmpA = new THREE.Vector3();
  const tmpB = new THREE.Vector3();
  const tmpC = new THREE.Vector3();
  const faceNormal = new THREE.Vector3();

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

  function explodeFaces(amount) {
    for (let i = 0; i < pos.count; i += 3) {
      tmpA.fromBufferAttribute(pos, i);
      tmpB.fromBufferAttribute(pos, i + 1);
      tmpC.fromBufferAttribute(pos, i + 2);

      faceNormal
        .subVectors(tmpB, tmpA)
        .cross(tmpC.clone().sub(tmpA))
        .normalize();

      tmpA.addScaledVector(faceNormal, amount);
      tmpB.addScaledVector(faceNormal, amount);
      tmpC.addScaledVector(faceNormal, amount);

      pos.setXYZ(i, tmpA.x, tmpA.y, tmpA.z);
      pos.setXYZ(i + 1, tmpB.x, tmpB.y, tmpB.z);
      pos.setXYZ(i + 2, tmpC.x, tmpC.y, tmpC.z);
    }

    pos.needsUpdate = true;
  }

  return {
    update(frame) {
      spikeTowards(doaState.direction, frame.volume / 1000);
      explodeFaces(0.1);
    },
    dispose() {
      scene.remove(mesh);
      geometry.dispose();
      material.dispose();
      lineMaterial.dispose();
    },
  };
}
