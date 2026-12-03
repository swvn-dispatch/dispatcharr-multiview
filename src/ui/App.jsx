import StyleEditor from './StyleEditor.jsx';

const { useState, useEffect, useCallback, useRef } = React;
const { Alert, Button, Group, Loader, Paper, Stack, Text, Title } = Mantine;

async function call(ui, action, params = {}) {
  const response = await ui.runAction(action, params);
  if (!response.success) throw new Error(response.error || 'Request failed');
  if (response.result?.status === 'error') throw new Error(response.result.message || 'Request failed');
  return response.result;
}

export default function App({ page, ui }) {
  const [data, setData] = useState(null);
  const [streams, setStreams] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const loading = useRef(false);
  const mounted = useRef(false);
  const load = useCallback(async () => {
    if (loading.current) return;
    loading.current = true;
    try {
      const result = await call(ui, page === 'streams' ? 'page_streams' : 'page_data');
      if (!mounted.current) return;
      setError('');
      if (page === 'streams') setStreams(result.active || []);
      else setData(result);
    } catch (err) { if (mounted.current) setError(err.message); }
    finally { loading.current = false; }
  }, [page, ui]);
  useEffect(() => {
    mounted.current = true;
    load();
    if (page !== 'streams') return () => { mounted.current = false; };
    const refresh = () => { if (!document.hidden) load(); };
    const timer = setInterval(refresh, 30000);
    document.addEventListener('visibilitychange', refresh);
    return () => { mounted.current = false; clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
  }, [page, load]);
  async function perform(action, params, message) {
    setBusy(true);
    try { await call(ui, action, params); if (message) await ui.notify({ message, color: 'teal' }); await load(); return true; }
    catch (err) { setError(err.message); return false; }
    finally { setBusy(false); }
  }
  return <Stack gap="lg">
    <Group justify="space-between"><div><Title order={2}>Multiview</Title><Text c="dimmed" size="sm">{page === 'styles' ? 'Custom layout editor' : 'Active multiviews (refreshes every 30 seconds)'}</Text></div>
      <Button variant="default" onClick={load} loading={busy}>Refresh page</Button></Group>
    {error && <Alert color="red" title="Multiview error" withCloseButton onClose={() => setError('')}>{error}</Alert>}
    {page === 'streams' ? streams === null ? <Loader /> : streams.length === 0 ? <Text c="dimmed">No active multiviews.</Text> : streams.map((stream) => <Paper key={stream.n} withBorder p="md"><Stack>
      <Group justify="space-between"><Text fw={600}>Layout {stream.n}</Text><Button variant="light" color="orange" loading={busy} onClick={() => perform('page_stream_command', { command: 'reload', layout: stream.n }, 'Reload requested')}>Reload layout</Button></Group>
      {(stream.channels || []).map((channel) => <Group key={channel.idx} justify="space-between"><Text>{channel.name}</Text><Button size="xs" variant="default" loading={busy} onClick={() => perform('page_stream_command', { command: 'reconnect', layout: stream.n, channel: channel.idx }, 'Reconnect requested')}>Reconnect</Button></Group>)}
    </Stack></Paper>) : !data ? <Loader /> : <StyleEditor data={data} perform={perform} busy={busy} />}
  </Stack>;
}
