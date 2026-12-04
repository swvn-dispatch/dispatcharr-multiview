import StylePreview from './StylePreview.jsx';

const { useEffect, useState } = React;
const { Alert, Button, Group, Modal, NumberInput, Paper, Select, SimpleGrid, Stack, Text, Textarea, TextInput, Title } = Mantine;

function LayoutField({ field, value, disabled, onSave }) {
  const [draft, setDraft] = useState(value ?? '');
  useEffect(() => setDraft(value ?? ''), [value]);
  const commit = () => { if (draft !== value && !(typeof draft === 'string' && field.type === 'number')) onSave(draft); };
  const props = { label: field.label, description: field.description, disabled, value: draft };
  if (field.type === 'select') return <Select {...props} searchable allowDeselect={false}
    data={(field.options || []).map((o) => ({ value: String(o.value), label: String(o.label) }))}
    onChange={(next) => { if (next !== null && next !== value) { setDraft(next); onSave(next); } }} />;
  if (field.type === 'number') return <NumberInput {...props} min={field.min} max={field.max} onChange={setDraft} onBlur={commit} />;
  if (field.type === 'text') return <Textarea {...props} autosize minRows={2} onChange={(event) => setDraft(event.currentTarget.value)} onBlur={commit} />;
  return <TextInput {...props} onChange={(event) => setDraft(event.currentTarget.value)} onBlur={commit} />;
}

function CompactStylePicker({ field, value, previews, disabled, onSave }) {
  const preview = previews?.[value];
  return <Group align="end" wrap="wrap">
    <div style={{ flex: '1 1 220px', minWidth: 0 }}><LayoutField field={field} value={value} disabled={disabled} onSave={onSave} /></div>
    <div style={{ width: 160, maxWidth: '100%' }}><StylePreview tiles={preview?.tiles} fallback={preview?.fallback} /></div>
  </Group>;
}

function ChannelRows({ id, fields, values, rowIds, busy, edit }) {
  const visibleFields = rowIds ? fields.slice(0, rowIds.length) : fields;
  const count = visibleFields.length;
  return <Paper withBorder p="md"><Stack gap="sm">
    <Group justify="space-between"><div><Text fw={600} size="sm">Channels</Text><Text size="xs" c="dimmed">Choose channels in tile order. Two to nine channels are supported.</Text></div>
      <Button size="xs" variant="light" disabled={busy || count >= 9} onClick={() => edit({ operation: 'add_channel', layout: id })}>Add channel</Button>
    </Group>
    {visibleFields.map((field, index) => {
      const rowId = rowIds?.[index];
      return <Group key={rowId || field.id} align="end" wrap="wrap">
        <div style={{ flex: '1 1 190px', minWidth: 0 }}><LayoutField field={{ ...field, label: `Channel ${index + 1}` }} value={values[field.id] ?? field.default ?? ''} disabled={busy}
          onSave={(value) => edit({ operation: 'set', layout: id, field: field.id, value, ...(rowId ? { row_id: rowId } : {}) })} /></div>
        <Group gap={4} wrap="nowrap" style={{ marginLeft: 'auto' }}>
          <Button size="xs" variant="default" disabled={busy || index === 0} aria-label={`Move channel ${index + 1} up`}
            onClick={() => edit({ operation: 'move_channel', layout: id, index: index + 1, step: -1, ...(rowId ? { row_id: rowId } : {}) })}>↑</Button>
          <Button size="xs" variant="default" disabled={busy || index === count - 1} aria-label={`Move channel ${index + 1} down`}
            onClick={() => edit({ operation: 'move_channel', layout: id, index: index + 1, step: 1, ...(rowId ? { row_id: rowId } : {}) })}>↓</Button>
          <Button size="xs" color="red" variant="light" disabled={busy || count <= 2 || !rowId} aria-label={`Remove channel ${index + 1}`}
            onClick={() => edit({ operation: 'remove_channel', layout: id, index: index + 1, row_id: rowId })}>Remove</Button>
        </Group>
      </Group>;
    })}
    {count < 2 && <Alert color="orange">Add at least two channel rows before using this layout.</Alert>}
  </Stack></Paper>;
}

export default function LayoutEditor({ data, busy, perform, ui }) {
  const [remove, setRemove] = useState(null);
  const [open, setOpen] = useState(null);
  const [notice, setNotice] = useState('');
  useEffect(() => { if (open && !data.order?.includes(open)) setOpen(null); }, [data.order, open]);
  async function edit(params) {
    const result = await perform('layouts.edit', params);
    if (result?.status === 'partial') setNotice(result.message);
    else if (result) setNotice('');
    return result;
  }
  const title = (id, index) => data.values[`multiview_${id}_name`] || `Multiview ${index + 1}`;
  const removeModal = <Modal opened={remove !== null} onClose={() => setRemove(null)} centered title="Remove layout">
    <Stack><Text>Remove this layout? Active streams using it will be stopped.</Text><Group justify="flex-end">
      <Button variant="default" onClick={() => setRemove(null)}>Cancel</Button>
      <Button color="red" onClick={() => { const id = remove; setRemove(null); if (open === id) setOpen(null); edit({ operation: 'remove', layout: id }); }}>Remove</Button>
    </Group></Stack>
  </Modal>;
  const alert = notice && <Alert color="orange" withCloseButton onClose={() => setNotice('')}>{notice}</Alert>;
  if (open && data.order.includes(open)) {
    const fields = data.fields[open] || [];
    const channels = fields.filter((field) => new RegExp(`^multiview_${open}_channel_\\d+$`).test(field.id));
    const selector = data.values[`multiview_${open}_selector_type`] || 'classic';
    const classic = selector === 'classic';
    let renderedChannels = false;
    return <Stack>{removeModal}
      <Group justify="space-between"><div><Title order={3}>{title(open, data.order.indexOf(open))}</Title><Text size="sm" c="dimmed">Changes save as you edit.</Text></div>
        <Button variant="default" onClick={() => setOpen(null)}>Back to layouts</Button></Group>
      {alert}
      <Paper withBorder p="lg"><Stack>
        {fields.map((field) => {
          if (classic && field.id === `multiview_${open}_channel_count`) return null;
          if (channels.includes(field)) {
            if (renderedChannels) return null;
            renderedChannels = true;
            return <ChannelRows key="channels" id={open} fields={channels} values={data.values} rowIds={data.row_ids?.[open]} busy={busy} edit={edit} />;
          }
          const value = data.values[field.id] ?? field.default ?? '';
          const save = (next) => edit({ operation: 'set', layout: open, field: field.id, value: next });
          if (field.id === `multiview_${open}_layout`) return <CompactStylePicker key={field.id} field={field} value={value} previews={data.previews?.[open]} disabled={busy} onSave={save} />;
          return <LayoutField key={field.id} field={field} value={value} disabled={busy} onSave={save} />;
        })}
      </Stack></Paper>
    </Stack>;
  }
  return <Stack>{removeModal}
    <Group justify="space-between"><div><Title order={3}>Layouts</Title><Text size="sm" c="dimmed">Edit layouts and channels, then regenerate the M3U and EPG when needed.</Text></div>
      <Button loading={busy} onClick={async () => { const result = await edit({ operation: 'add' }); if (result?.layout) setOpen(result.layout); }}>Add layout</Button></Group>
    {alert}
    <SimpleGrid cols={{ base: 1, sm: 2, xl: 3 }}>
      {(data.order || []).map((id, index) => {
        const fields = data.fields[id] || [];
        const styleField = fields.find((field) => field.id === `multiview_${id}_layout`);
        const style = data.values[`multiview_${id}_layout`] ?? styleField?.default ?? 'auto';
        const styleName = styleField?.options?.find((option) => option.value === style)?.label || style;
        const selector = data.values[`multiview_${id}_selector_type`] || 'classic';
        const count = data.values[`multiview_${id}_channel_count`];
        const preview = data.previews?.[id]?.[style];
        const name = title(id, index);
        return <Paper key={id} withBorder radius="md" p="md"><Stack gap="sm">
          <StylePreview tiles={preview?.tiles} fallback={preview?.fallback} targets={data.targets?.[id] || []} ui={ui} />
          <div><Text fw={600}>{name}</Text><Text size="xs" c="dimmed">{styleName} · {selector === 'regex' ? 'Regex' : 'Classic'}{count != null ? ` · ${count} ${selector === 'regex' ? 'maximum' : 'channels'}` : ''}</Text></div>
          <Group gap="xs" wrap="wrap"><Button size="xs" variant="light" onClick={() => setOpen(id)} aria-label={`Edit ${name}`}>Edit</Button>
            <Button size="xs" variant="default" disabled={busy || index === 0} onClick={() => edit({ operation: 'move', layout: id, step: -1 })} aria-label={`Move ${name} up`}>↑</Button>
            <Button size="xs" variant="default" disabled={busy || index === data.order.length - 1} onClick={() => edit({ operation: 'move', layout: id, step: 1 })} aria-label={`Move ${name} down`}>↓</Button>
            <Button size="xs" color="red" variant="light" disabled={busy || data.order.length <= 1} onClick={() => setRemove(id)} aria-label={`Remove ${name}`}>Remove</Button></Group>
        </Stack></Paper>;
      })}
    </SimpleGrid>
  </Stack>;
}
