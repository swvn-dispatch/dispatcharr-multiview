const { Text } = Mantine;
const { useEffect, useState } = React;

const cache = new Map();
const queue = [];
let active = 0;
function loadLogo(ui, id) {
  const cached = cache.get(id);
  if (cached && cached.expires > Date.now()) return cached.promise;
  const promise = new Promise((resolve) => {
    queue.push(async () => {
      try { resolve(await ui.loadImage({ type: 'logo', id })); }
      catch { resolve(null); }
      finally { active--; drain(); }
    });
    drain();
  });
  cache.set(id, { promise, expires: Date.now() + 5 * 60 * 1000 });
  if (cache.size > 32) cache.delete(cache.keys().next().value);
  return promise;
}
function drain() {
  while (active < 4 && queue.length) { active++; queue.shift()(); }
}

function Logo({ target, ui, index }) {
  const [src, setSrc] = useState(null);
  useEffect(() => {
    let mounted = true;
    setSrc(null);
    if (target?.logo_id && ui?.loadImage) loadLogo(ui, target.logo_id).then((value) => { if (mounted) setSrc(value); });
    return () => { mounted = false; };
  }, [target?.logo_id, ui]);
  return src ? <img src={src} alt={target?.name || `Channel ${index + 1}`} style={{ maxWidth: '80%', maxHeight: '80%', objectFit: 'contain' }} /> : <span>{index + 1}</span>;
}

export default function StylePreview({ tiles, fallback = false, targets, ui }) {
  if (!Array.isArray(tiles) || !tiles.length) return <Text size="xs" c="dimmed">Preview unavailable</Text>;
  return <>
    <div aria-label={`${fallback ? 'Preview uses Auto Grid fallback' : 'Layout preview'}${targets?.length ? `: ${targets.map((target) => target.name).join(', ')}` : ''}`} role="img"
      style={{ position: 'relative', aspectRatio: '16 / 9', width: '100%', background: '#10151d', overflow: 'hidden', borderRadius: 4 }}>
      {tiles.map(([x, y, w, h], index) => <div key={index} title={targets?.[index]?.name} style={{ position: 'absolute', left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%`, border: targets ? '1px solid #868e96' : '1px solid var(--mantine-color-teal-5)', background: targets ? '#495057' : 'rgba(18,184,134,.22)', color: 'white', display: 'flex', alignItems: 'center', justifyContent: 'center', boxSizing: 'border-box', fontSize: 12 }}>{targets ? <Logo target={targets[index]} ui={ui} index={index} /> : index + 1}</div>)}
    </div>
    {fallback && <Text size="xs" c="orange">Falls back to Auto Grid for this channel count</Text>}
  </>;
}
