// Host-only caller of Forge's actual File > Open and File > Save codec.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { extname } from 'node:path';

registerHooks({
  resolve(specifier, context, next) {
    const local = context.parentURL?.endsWith('.ts') && specifier.startsWith('.') && !extname(specifier);
    return next(local ? specifier + '.ts' : specifier, context);
  }
});
const { encodeProjectFile, restoreProjectFile, loadPersistedProject } =
  await import('./offline/projectPersistence.ts');

function assembly(x, width) {
  return {
    project: { projectName: 'Guide stop', materialId: 'MAT-STEEL-STRUCT', material: 'Structural Steel',
      hasFurniture: false, furnitureType: null, loadKg: 0, aiImproved: false },
    members: [], parts: [], customMaterials: [], sketch: null,
    bodyParts: [
      { id: 'plate-001', name: 'Mounting plate', type: 'plate', lengthUnit: 'mm', materialId: 'm1',
        position: { x: 0, y: 0, z: 0 }, size: { x: 160, y: 8, z: 60 } },
      { id: 'stop-002', name: 'Adjustable stop', type: 'box', lengthUnit: 'm', materialId: 'm2',
        position: { x, y: 0.014, z: 0 }, size: { x: width, y: 0.020, z: 0.040 } },
    ],
    bodyJoints: [{ id: 'assembly-link', type: 'bolt', partAId: 'plate-001', partBId: 'stop-002',
      position: { x, y: 0.004, z: 0 }, size: 0.006 }],
  };
}

const action = process.argv[2];
if (action === 'create') {
  process.stdout.write(encodeProjectFile(assembly(0.026, 0.018)));
} else {
  const raw = readFileSync(0, 'utf8');
  const restored = restoreProjectFile(raw);
  const loaded = loadPersistedProject();
  assert.deepEqual(loaded.warnings, []);
  // Restore and export stamp independent wall-clock times.
  assert(Number.isFinite(restored.savedAt) && Number.isFinite(loaded.data.savedAt));
  assert.deepEqual(loaded.data, { ...restored, savedAt: loaded.data.savedAt });
  const expected = assembly(action === 'move' ? 0.026 : 0.040,
    ['reopen', 'reject'].includes(action) ? 0.022 : 0.018);
  for (const bytes of [raw, encodeProjectFile(loaded.data)]) {
    const { savedAt, ...file } = JSON.parse(bytes);
    assert(Number.isFinite(savedAt));
    assert.deepEqual(file, { version: 1, ...expected });
  }
  if (action === 'reject') {
    const controls = {};
    function refuse(name, change, reason) {
      const doc = JSON.parse(raw);
      change(doc);
      assert.throws(() => restoreProjectFile(JSON.stringify(doc)), reason);
      assert.deepEqual(loadPersistedProject(), loaded);
      controls[name] = doc;
    }
    refuse('unit', p => p.bodyParts[0].lengthUnit = 'bad', /Invalid project record at bodyParts/);
    refuse('duplicate', p => p.bodyParts[1].id = 'plate-001', /duplicate ID/);
    refuse('geometry', p => p.bodyParts[0].droppedCustomGeometry = true, /was not saved/);
    refuse('index', p => p.bodyParts[0].customGeometryJson = {data:{
      attributes:{position:{type:'Float32Array', itemSize:3, array:[0,0,0]}},
      index:{type:'Uint16Array', array:[123]}
    }}, /Geometry of "Mounting plate" could not be restored/);
    refuse('timestamp', p => delete p.savedAt, /Invalid project save timestamp/);
    refuse('missing', p => p.bodyJoints[0].partBId = 'missing', /references missing part/);
    refuse('version', p => p.version = 2, /schema v2 unsupported/);
    process.stdout.write(JSON.stringify(controls));
  } else if (action === 'move') {
    restored.bodyParts[1].position.x = restored.bodyJoints[0].position.x = 0.040;
    process.stdout.write(encodeProjectFile(restored));
  } else if (action === 'resize') {
    restored.bodyParts[1].size.x = 0.022;
    process.stdout.write(encodeProjectFile(restored));
  } else {
    assert(['reopen', 'fallback'].includes(action));
  }
}
