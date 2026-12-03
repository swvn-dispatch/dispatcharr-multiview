const { Text } = Mantine;

export default function StylePreview({ tiles, fallback = false }) {
  if (!Array.isArray(tiles) || !tiles.length) return <Text size="xs" c="dimmed">Preview unavailable</Text>;
  return <>
    <div aria-label={fallback ? 'Preview uses Auto Grid fallback' : 'Layout preview'} role="img"
      style={{ position: 'relative', aspectRatio: '16 / 9', width: '100%', background: '#10151d', overflow: 'hidden', borderRadius: 4 }}>
      {tiles.map(([x, y, w, h], index) => <div key={index} style={{ position: 'absolute', left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%`, border: '1px solid var(--mantine-color-teal-5)', background: 'rgba(18,184,134,.22)', color: 'white', display: 'flex', alignItems: 'center', justifyContent: 'center', boxSizing: 'border-box', fontSize: 12 }}>{index + 1}</div>)}
    </div>
    {fallback && <Text size="xs" c="orange">Falls back to Auto Grid for this channel count</Text>}
  </>;
}
