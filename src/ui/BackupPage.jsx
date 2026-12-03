const { useState } = React;
const { Alert, Button, Group, Modal, Paper, Stack, Text, Title } = Mantine;
const MAX_FILE_BYTES = 64 * 1024 * 1024;

export default function BackupPage({ ui, perform, busy }) {
  const [pending, setPending] = useState(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);
  async function exportBackup() {
    setExporting(true);
    setError('');
    try {
      const response = await ui.request('backup.export', {});
      if (!response.success) throw new Error(response.error || 'Could not export backup');
      const content = JSON.stringify(response.result, null, 2);
      await ui.downloadFile(`multiview-backup-${new Date().toISOString().slice(0, 10)}.json`, content, { mimeType: 'application/json' });
    } catch (err) { setError(err.message); }
    finally { setExporting(false); }
  }
  async function choose(event) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    try {
      if (file.size > MAX_FILE_BYTES) throw new Error('Backup file exceeds 64 MiB');
      const value = JSON.parse(await file.text());
      if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Backup must be a JSON object');
      setError(''); setPending(value);
    } catch (err) { setError(err.message || 'Could not read backup'); }
  }
  async function restore() {
    const value = pending;
    setPending(null);
    const result = await perform('backup.restore', { backup: value });
    if (result) setMessage([result.message || 'Backup restored.', ...(result.warnings || [])].join(' '));
  }
  return <Stack>
    <Modal opened={pending !== null} onClose={() => setPending(null)} title="Restore backup" centered>
      <Stack><Text>Restoring replaces current layouts, custom styles, and settings included in the backup. It can enable legacy API access. Channel IDs are installation-specific. Background image files are not included.</Text>
        <Group justify="flex-end"><Button variant="default" onClick={() => setPending(null)}>Cancel</Button><Button color="red" onClick={restore}>Restore backup</Button></Group>
      </Stack>
    </Modal>
    <Title order={3}>Backup &amp; Restore</Title>
    {error && <Alert color="red" withCloseButton onClose={() => setError('')}>{error}</Alert>}
    {message && <Alert color="yellow" withCloseButton onClose={() => setMessage('')}>{message}</Alert>}
    <Paper withBorder p="lg"><Stack><Text>Export Multiview settings, layouts, and custom styles as JSON. Review the file before sharing; it can include sensitive settings.</Text>
      <Text size="sm" c="dimmed">Background image files are not included. Their references remain in the backup and may not work on another installation.</Text>
      <Group><Button onClick={exportBackup} loading={exporting} disabled={busy}>Download backup</Button>
        <Button component="label" variant="light" disabled={busy || exporting}>Choose backup to restore<input type="file" accept="application/json,.json" hidden onChange={choose} /></Button>
      </Group></Stack></Paper>
  </Stack>;
}
