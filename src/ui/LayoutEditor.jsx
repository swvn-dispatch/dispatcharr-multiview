import StylePreview from './StylePreview.jsx';

const { useEffect, useState } = React;
const { Alert, Button, Group, Modal, NumberInput, Paper, Select, SimpleGrid, Stack, Text, Textarea, TextInput, Title, UnstyledButton } = Mantine;

function LayoutStylePicker({ field, value, previews, disabled, onSave }) {
  return <Stack gap="xs"><Text size="sm" fw={500}>{field.label}</Text><Text size="xs" c="dimmed">{field.description}</Text>
    <SimpleGrid cols={{ base: 1, xs: 2, md: 3 }}>
      {(field.options || []).map((option) => <UnstyledButton key={option.value} disabled={disabled} aria-pressed={value === option.value}
        onClick={() => { if (value !== option.value) onSave(option.value); }}
        style={{ border: `2px solid ${value === option.value ? 'var(--mantine-color-teal-5)' : 'var(--mantine-color-default-border)'}`, borderRadius: 6, padding: 8 }}>
        <Stack gap="xs"><StylePreview tiles={previews?.[option.value]?.tiles} fallback={previews?.[option.value]?.fallback} />
          <Text size="sm" fw={500}>{option.label}</Text></Stack>
      </UnstyledButton>)}
    </SimpleGrid>
  </Stack>;
}

function LayoutField({ field, value, disabled, onSave, onMove }) {
  const [draft, setDraft] = useState(value ?? '');
  useEffect(() => setDraft(value ?? ''), [value]);
  const commit = () => { if (draft !== value && !(typeof draft === 'string' && field.type === 'number')) onSave(draft); };
  const props = { label: field.label, description: field.description, disabled, value: draft };
  let input;
  if (field.type === 'select') {
    input = <Select {...props} searchable allowDeselect={false} data={(field.options || []).map((o) => ({ value: String(o.value), label: String(o.label) }))}
      onChange={(next) => { if (next !== null && next !== value) { setDraft(next); onSave(next); } }} />;
  } else if (field.type === 'number') {
    input = <NumberInput {...props} min={field.min} max={field.max} onChange={setDraft} onBlur={commit} />;
  } else if (field.type === 'text') {
    input = <Textarea {...props} autosize minRows={2} onChange={(event) => setDraft(event.currentTarget.value)} onBlur={commit} />;
  } else {
    input = <TextInput {...props} onChange={(event) => setDraft(event.currentTarget.value)} onBlur={commit} />;
  }
  return <Group align="end" wrap="nowrap"><div style={{ flex: 1, minWidth: 0 }}>{input}</div>{onMove && <Group gap="xs" wrap="nowrap">
    <Button size="xs" variant="default" disabled={disabled || !onMove.up} onClick={() => onMove.move(-1)} aria-label={`Move ${field.label} up`}>↑</Button>
    <Button size="xs" variant="default" disabled={disabled || !onMove.down} onClick={() => onMove.move(1)} aria-label={`Move ${field.label} down`}>↓</Button>
  </Group>}</Group>;
}

export default function LayoutEditor({ data, busy, perform }) {
  const [remove, setRemove] = useState(null);
  const [notice, setNotice] = useState('');
  async function edit(params) {
    const result = await perform('layouts.edit', params);
    if (result?.status === 'partial') setNotice(result.message);
    else if (result) setNotice('');
  }
  return <Stack>
    <Modal opened={remove !== null} onClose={() => setRemove(null)} centered title="Remove layout">
      <Stack><Text>Remove this layout? Active streams using it will be stopped.</Text><Group justify="flex-end">
        <Button variant="default" onClick={() => setRemove(null)}>Cancel</Button>
        <Button color="red" onClick={() => { const id = remove; setRemove(null); edit({ operation: 'remove', layout: id }); }}>Remove</Button>
      </Group></Stack>
    </Modal>
    <Group justify="space-between"><div><Title order={3}>Layouts</Title><Text size="sm" c="dimmed">Changes save as you edit. Regenerate M3U and EPG after changing stream settings.</Text></div>
      <Button loading={busy} onClick={() => edit({ operation: 'add' })}>Add layout</Button></Group>
    {notice && <Alert color="orange" withCloseButton onClose={() => setNotice('')}>{notice}</Alert>}
    {(data.order || []).map((id, position) => {
      const fields = data.fields[id] || [];
      const channels = fields.filter((field) => new RegExp(`^multiview_${id}_channel_\\d+$`).test(field.id));
      return <Paper key={id} withBorder p="lg"><Stack>
        <Group justify="space-between"><Title order={4}>{data.values[`multiview_${id}_name`] || `Multiview ${position + 1}`}</Title><Group gap="xs">
          <Button size="xs" variant="default" disabled={busy || position === 0} onClick={() => edit({ operation: 'move', layout: id, step: -1 })}>Move up</Button>
          <Button size="xs" variant="default" disabled={busy || position === data.order.length - 1} onClick={() => edit({ operation: 'move', layout: id, step: 1 })}>Move down</Button>
          <Button size="xs" color="red" variant="light" disabled={busy || data.order.length <= 1} onClick={() => setRemove(id)}>Remove</Button>
        </Group></Group>
        {fields.map((field) => {
          if (field.id === `multiview_${id}_layout`) return <LayoutStylePicker key={field.id} field={field}
            value={data.values[field.id] ?? field.default} previews={data.previews?.[id]} disabled={busy}
            onSave={(value) => edit({ operation: 'set', layout: id, field: field.id, value })} />;
          const channelIndex = channels.findIndex((channel) => channel.id === field.id);
          const onMove = channelIndex < 0 ? null : { up: channelIndex > 0, down: channelIndex < channels.length - 1,
            move: (step) => edit({ operation: 'move_channel', layout: id, index: channelIndex + 1, step }) };
          return <LayoutField key={field.id} field={field} value={data.values[field.id] ?? field.default ?? ''} disabled={busy}
            onSave={(value) => edit({ operation: 'set', layout: id, field: field.id, value })} onMove={onMove} />;
        })}
      </Stack></Paper>;
    })}
  </Stack>;
}
