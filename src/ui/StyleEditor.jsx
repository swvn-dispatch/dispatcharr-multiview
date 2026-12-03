import { resolveElements } from './styleResolve.js';
import StylePreview from './StylePreview.jsx';

const { useState, useEffect, useRef } = React;
const { Alert, Button, Group, Modal, NumberInput, Paper, Select, SimpleGrid, Stack, Text, TextInput, Title } = Mantine;

function Editor({ id, style, close, save, busy }) {
  const [name, setName] = useState(style.name || '');
  const [elements, setElements] = useState(() => (style.elements || []).map((e) => ({ ...e })));
  const [selected, setSelected] = useState(null);
  const [previewCount, setPreviewCount] = useState(4);
  const canvas = useRef(null);
  const drag = useRef(null);
  const current = elements[selected];
  const update = (idx, patch) => setElements((list) => list.map((el, i) => i === idx ? { ...el, ...patch } : el));
  const begin = (event, idx, resize) => {
    event.preventDefault(); event.stopPropagation();
    setSelected(idx);
    const box = canvas.current.getBoundingClientRect();
    drag.current = { idx, resize, startX: event.clientX, startY: event.clientY, box, element: elements[idx] };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const move = (event) => {
    const d = drag.current;
    if (!d) return;
    const dx = (event.clientX - d.startX) / d.box.width;
    const dy = (event.clientY - d.startY) / d.box.height;
    const clamp = (v, lo, hi) => Math.round(Math.max(lo, Math.min(hi, v)) * 1000) / 1000;
    if (d.resize) update(d.idx, { w: clamp(d.element.w + dx, 0.01, 1 - d.element.x), h: clamp(d.element.h + dy, 0.01, 1 - d.element.y) });
    else update(d.idx, { x: clamp(d.element.x + dx, 0, 1 - d.element.w), y: clamp(d.element.y + dy, 0, 1 - d.element.h) });
  };
  const add = (type) => { setElements((list) => [...list, { id: Math.random().toString(16).slice(2, 10), type, x: 0.1, y: 0.1, w: 0.3, h: 0.3, valign: 'center', halign: 'center', ...(type === 'row' ? { direction: 'horizontal' } : {}) }]); setSelected(elements.length); };
  const reorder = (step) => {
    const dest = selected + step;
    if (dest < 0 || dest >= elements.length) return;
    setElements((list) => { const result = [...list]; [result[selected], result[dest]] = [result[dest], result[selected]]; return result; });
    setSelected(dest);
  };
  const resolved = resolveElements(elements, Number(previewCount) || 1);
  return <Stack>
    <Group justify="space-between"><Title order={3}>Edit custom style</Title><Group><Button variant="default" onClick={close}>Cancel</Button><Button loading={busy} onClick={() => save({ operation: 'save', id, name, elements })}>Save style</Button></Group></Group>
    <TextInput label="Style name" value={name} onChange={(e) => setName(e.currentTarget.value)} />
    <Text size="sm" c="dimmed">Drag an element to move it. Drag its bottom-right corner to resize. Element order controls channel assignment.</Text>
    <Group><Button size="xs" onClick={() => add('static')}>Add static tile</Button><Button size="xs" onClick={() => add('row')}>Add auto row</Button><Button size="xs" onClick={() => add('grid')}>Add auto grid</Button></Group>
    <div ref={canvas} style={{ position: 'relative', aspectRatio: '16 / 9', width: '100%', maxWidth: 960, background: '#10151d', border: '1px solid #65717f', overflow: 'hidden', touchAction: 'none' }}>
      {elements.map((el, idx) => <div key={el.id} onPointerDown={(e) => begin(e, idx, false)} onPointerMove={move} onPointerUp={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }}
        style={{ position: 'absolute', left: `${el.x * 100}%`, top: `${el.y * 100}%`, width: `${el.w * 100}%`, height: `${el.h * 100}%`, border: `2px ${el.type === 'static' ? 'solid' : 'dashed'} ${selected === idx ? '#ffd43b' : '#4dabf7'}`, background: 'rgba(51,154,240,.20)', color: 'white', cursor: 'move', touchAction: 'none', boxSizing: 'border-box' }}>
        <span style={{ fontSize: 12, pointerEvents: 'none' }}>{idx + 1}: {el.type}</span>
        <div onPointerDown={(e) => begin(e, idx, true)} onPointerMove={move} onPointerUp={() => { drag.current = null; }} onLostPointerCapture={() => { drag.current = null; }} style={{ position: 'absolute', right: 0, bottom: 0, width: 16, height: 16, background: '#ffd43b', cursor: 'nwse-resize', touchAction: 'none' }} />
      </div>)}
    </div>
    {current && <Paper withBorder p="md"><Stack><Group justify="space-between"><Text fw={600}>Element {selected + 1}: {current.type}</Text><Group><Button size="xs" variant="default" onClick={() => reorder(-1)}>Up</Button><Button size="xs" variant="default" onClick={() => reorder(1)}>Down</Button><Button size="xs" color="red" variant="light" onClick={() => { setElements((list) => list.filter((_, i) => i !== selected)); setSelected(null); }}>Remove</Button></Group></Group>
      <Group grow>{['x', 'y', 'w', 'h'].map((key) => <NumberInput key={key} label={key.toUpperCase()} value={current[key]} min={0} max={1} step={0.01} decimalScale={3} onChange={(value) => { if (typeof value === 'number') { const max = key === 'x' ? 1 - current.w : key === 'y' ? 1 - current.h : key === 'w' ? 1 - current.x : 1 - current.y; update(selected, { [key]: Math.max(key === 'w' || key === 'h' ? 0.01 : 0, Math.min(max, value)) }); } }} />)}</Group>
      <Group grow><Select label="Vertical alignment" value={current.valign || 'center'} data={['top', 'center', 'bottom']} onChange={(value) => value && update(selected, { valign: value })} /><Select label="Horizontal alignment" value={current.halign || 'center'} data={['left', 'center', 'right']} onChange={(value) => value && update(selected, { halign: value })} />
      {current.type === 'row' && <Select label="Direction" value={current.direction || 'horizontal'} data={['horizontal', 'vertical']} onChange={(value) => value && update(selected, { direction: value })} />}
      {current.type !== 'static' && <NumberInput label="Maximum tiles (empty = unlimited)" min={1} max={100} value={current.max ?? ''} onChange={(value) => update(selected, { max: value === '' ? null : value })} />}</Group>
    </Stack></Paper>}
    <Group><NumberInput label="Preview channels" value={previewCount} min={1} max={20} onChange={setPreviewCount} /></Group>
    {!resolved ? <Alert color="orange">These elements do not cover the selected channel count.</Alert> : <div style={{ position: 'relative', aspectRatio: '16 / 9', width: '100%', maxWidth: 480, background: '#10151d', border: '1px solid #65717f' }}>{resolved.map(([x,y,w,h], i) => <div key={i} style={{ position: 'absolute', left: `${x*100}%`, top: `${y*100}%`, width: `${w*100}%`, height: `${h*100}%`, border: '1px solid #4dabf7', background: 'rgba(51,154,240,.2)', boxSizing: 'border-box', color: 'white' }}>{i + 1}</div>)}</div>}
  </Stack>;
}

export default function StyleEditor({ data, perform, busy, ui }) {
  const [open, setOpen] = useState(null);
  const [removing, setRemoving] = useState(null);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => { if (open && !data.styles[open]) setOpen(null); }, [data, open]);
  async function importStyles(event) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    try {
      if (file.size > 64 * 1024 * 1024) throw new Error('Style file exceeds 64 MiB');
      const styles = JSON.parse(await file.text());
      if (!styles || typeof styles !== 'object' || Array.isArray(styles)) throw new Error('Style file must be a JSON object');
      setError('');
      const result = await perform('styles.import', { styles });
      if (result) setNotice(`Imported ${result.count} style(s).`);
    } catch (err) { setError(err.message || 'Could not read style file'); }
  }
  async function exportStyle(id) {
    const style = data.styles[id];
    const safeId = String(id).replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 80) || 'style';
    try {
      setError('');
      await ui.downloadFile(`multiview-style-${safeId}.json`, JSON.stringify({ name: style.name, elements: style.elements || [] }, null, 2), { mimeType: 'application/json' });
      if (style.background_image) setNotice('The exported style does not include its background image.');
    } catch (err) { setError(err.message || 'Could not export style'); }
  }
  if (open && data.styles[open]) return <Editor key={open} id={open} style={data.styles[open]} close={() => setOpen(null)} busy={busy} save={async (payload) => { if (await perform('styles.edit', payload, 'Style saved')) setOpen(null); }} />;
  const ids = [...new Set([...(data.style_order || []), ...Object.keys(data.styles || {})])].filter((id) => data.styles[id]);
  return <Stack><Modal opened={removing !== null} onClose={() => setRemoving(null)} centered title="Remove custom style"><Stack><Text>Remove this style? Layouts using it will need a new style.</Text><Group justify="flex-end"><Button variant="default" onClick={() => setRemoving(null)}>Cancel</Button><Button color="red" onClick={() => { const id = removing; setRemoving(null); perform('styles.edit', { operation: 'remove', id }, 'Style removed'); }}>Remove</Button></Group></Stack></Modal>
    <Group justify="space-between"><Title order={3}>Custom layout styles</Title><Group><Button component="label" variant="default" disabled={busy}>Import styles<input type="file" accept="application/json,.json" hidden onChange={importStyles} /></Button><Button loading={busy} onClick={() => perform('styles.edit', { operation: 'add' }, 'Style added')}>Add style</Button></Group></Group>
    {error && <Alert color="red" withCloseButton onClose={() => setError('')}>{error}</Alert>}
    {notice && <Alert color="yellow" withCloseButton onClose={() => setNotice('')}>{notice}</Alert>}
    {ids.length === 0 && <Text c="dimmed">No custom styles yet.</Text>}
    <SimpleGrid cols={{ base: 1, xs: 2, md: 3 }}>{ids.map((id) => {
      const elements = Array.isArray(data.styles[id].elements) ? data.styles[id].elements : [];
      const count = elements.some((element) => element?.type !== 'static') ? 4 : Math.max(elements.length, 1);
      let tiles;
      try { tiles = resolveElements(elements, count); } catch { tiles = null; }
      return <Paper key={id} withBorder p="md"><Stack><StylePreview tiles={tiles} /><div><Text fw={600}>{data.styles[id].name || id}</Text><Text size="xs" c="dimmed">{elements.length} elements</Text></div><Group><Button variant="light" onClick={() => setOpen(id)}>Edit</Button><Button variant="default" onClick={() => exportStyle(id)}>Export</Button><Button color="red" variant="light" onClick={() => setRemoving(id)}>Remove</Button></Group></Stack></Paper>;
    })}</SimpleGrid>
  </Stack>;
}
