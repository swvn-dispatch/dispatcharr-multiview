import StyleEditor from './StyleEditor.jsx';
import LayoutEditor from './LayoutEditor.jsx';
import BackupPage from './BackupPage.jsx';

const { useState, useEffect, useCallback, useRef } = React;
const { Alert, Button, Group, Loader, Paper, Stack, Text, Title } = Mantine;

async function call(ui, action, params = {}) {
  const response = await ui.request(action, params);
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
  const mutations = useRef(Promise.resolve());
  const load = useCallback(async () => {
    if (page === 'backup') return;
    if (loading.current) return;
    loading.current = true;
    try {
      const result = await call(ui, page === 'streams' ? 'streams.list' : page === 'layouts' ? 'layouts.list' : 'styles.list');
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
    const timer = setInterval(refresh, 5000);
    document.addEventListener('visibilitychange', refresh);
    return () => { mounted.current = false; clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
  }, [page, load]);
  function perform(action, params, message) {
    setBusy(true);
    const run = async () => {
      try { const result = await call(ui, action, params); if (message) await ui.notify({ message, color: 'teal' }); await load(); return result; }
      catch (err) { if (mounted.current) setError(err.message); return false; }
    };
    const next = mutations.current.then(run, run);
    mutations.current = next;
    next.finally(() => { if (mounted.current && mutations.current === next) setBusy(false); });
    return next;
  }
  return <Stack gap="lg">
    <Group justify="space-between"><div><Title order={2}>Multiview</Title><Text c="dimmed" size="sm">{page === 'layouts' ? 'Layout settings and channels' : page === 'styles' ? 'Custom style editor' : page === 'backup' ? 'Backup and restore' : 'Active multiviews (refreshes every 5 seconds)'}</Text></div>
      {page !== 'backup' && <Button variant="default" onClick={load} loading={busy}>Refresh page</Button>}</Group>
    {error && <Alert color="red" title="Multiview error" withCloseButton onClose={() => setError('')}>{error}</Alert>}
    {page === 'streams' ? streams === null ? <Loader /> : streams.length === 0 ? <Text c="dimmed">No active multiviews.</Text> : streams.map((stream) => <Paper key={stream.n} withBorder p="md"><Stack>
      <Group justify="space-between"><Text fw={600}>{stream.name || 'Unknown layout'}</Text><Button variant="light" color="orange" loading={busy} onClick={() => perform('streams.command', { command: 'reload', layout: stream.n }, 'Reload requested')}>Reload layout</Button></Group>
      {(stream.channels || []).map((channel) => <Group key={channel.idx} justify="space-between"><Text>{channel.name}</Text><Button size="xs" variant="default" loading={busy} onClick={() => perform('streams.command', { command: 'reconnect', layout: stream.n, channel: channel.idx }, 'Reconnect requested')}>Reconnect</Button></Group>)}
    </Stack></Paper>) : page === 'backup' ? <BackupPage ui={ui} perform={perform} busy={busy} /> : !data ? <Loader /> : page === 'layouts' ? <LayoutEditor data={data} perform={perform} busy={busy} ui={ui} /> : <StyleEditor data={data} perform={perform} busy={busy} ui={ui} />}
  </Stack>;
}
