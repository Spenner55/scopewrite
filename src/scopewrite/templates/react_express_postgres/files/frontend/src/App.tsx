import { useEffect, useState } from 'react'
import Dashboard from './pages/Dashboard'

function App() {
  const [apiStatus, setApiStatus] = useState<'loading' | 'ok' | 'error'>('loading')

  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then(() => setApiStatus('ok'))
      .catch(() => setApiStatus('error'))
  }, [])

  return (
    <div style={{ minHeight: '100vh' }}>
      <header style={{
        padding: '1rem 2rem',
        borderBottom: '1px solid #1e293b',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
      }}>
        <h1 style={{ fontSize: '1.25rem', fontWeight: 700 }}>{{APP_TITLE}}</h1>
        <span style={{
          fontSize: '0.75rem',
          padding: '0.25rem 0.5rem',
          borderRadius: '4px',
          background: apiStatus === 'ok' ? '#166534' : apiStatus === 'error' ? '#7f1d1d' : '#1e293b',
          color: apiStatus === 'ok' ? '#86efac' : apiStatus === 'error' ? '#fca5a5' : '#94a3b8',
        }}>
          API {apiStatus === 'loading' ? '…' : apiStatus === 'ok' ? 'connected' : 'unreachable'}
        </span>
      </header>
      <main style={{ padding: '2rem' }}>
        <Dashboard />
      </main>
    </div>
  )
}

export default App
