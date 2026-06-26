import * as THREE from "three";

export function createArrowStyle({ scene, doaState }) {
  const material = new THREE.MeshPhongMaterial({ color: "green" });

  const cylinderGeometry = new THREE.CylinderGeometry(0.01, 0.03, 0.3, 64);
  const cylinder = new THREE.Mesh(cylinderGeometry, material);
  cylinder.position.y = 0.15;

  const sphereGeometry = new THREE.SphereGeometry(0.03, 64);
  const sphere = new THREE.Mesh(sphereGeometry, material);

  const tipGeometry = new THREE.ConeGeometry(0.03, 0.03, 64);
  const arrowTip = new THREE.Mesh(tipGeometry, material);
  arrowTip.position.y = 0.15;
  cylinder.add(arrowTip);

  const arrow = new THREE.Object3D();
  arrow.add(cylinder);

  const group = new THREE.Group();
  group.add(sphere);
  group.add(arrow);
  scene.add(group);

  const up = new THREE.Vector3(0, 1, 0);
  const q = new THREE.Quaternion();

  return {
    update(frame) {
      arrow.scale.set(1, frame.volume / 1000 + 1, 1);
      q.setFromUnitVectors(up, doaState.direction);
      arrow.quaternion.copy(q);
      arrow.position.set(0, 0, 0);
    },
    dispose() {
      scene.remove(group);
      cylinderGeometry.dispose();
      sphereGeometry.dispose();
      tipGeometry.dispose();
      material.dispose();
    },
  };
}
