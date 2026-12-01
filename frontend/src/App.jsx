import React, { useState, useEffect, useRef } from 'react';
import { LanguageProvider } from './i18n/i18nContext';
import { AuthProvider, useAuth } from './hooks/useAuth';
import ToastProvider from './components/common/Toast';
import AppLayout from './layouts/AppLayout';
import ErrorBoundary from './components/common/ErrorBoundary';
import { api } from './services/api';

function BackendStatusBanner({ onRecovered }) {
  const [status, setStatus] = useState(null);
  const [probing, setProbing] = useState(false);
  const probingRef = useRef(false);
  const pollCountRef = useRef(0);

  useEffect(() => {
    let active = true;
    let pollTimer = null;

    const verifyHealth = async () => {
      if (!active || probingRef.current) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      pollCountRef.current += 1;
      try {
        probingRef.current = true;
        setProbing(true);
        await api.system.live({ timeout: 8000, maxRetries: 0 });
        if (active) {
          setStatus(null);
          pollCountRef.current = 0;
          if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
          }
          if (onRecovered) onRecovered();
        }
      } catch {
        // Bound automatic background wake-up retries to avoid infinite polling loops
        if (pollCountRef.current >= 6 && pollTimer) {
          clearInterval(pollTimer);
          pollTimer = null;
          if (active) {
            setStatus({
              message: 'Backend server is still unavailable or waking up. Click Retry Now when ready.',
              retrying: false,
            });
          }
        }
      } finally {
        probingRef.current = false;
        if (active) setProbing(false);
      }
    };

    const handleBackendStatus = (ev) => {
      if (!active || !ev?.detail) return;
      if (ev.detail.available === true) {
        setStatus(null);
        pollCountRef.current = 0;
        if (pollTimer) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
      } else if (ev.detail.available === false) {
        pollCountRef.current = 0;
        setStatus({
          message: ev.detail.message || 'Backend server is waking up or temporarily unreachable. Retrying...',
          retrying: Boolean(ev.detail.retrying),
        });
        if (!pollTimer) {
          pollTimer = setInterval(verifyHealth, 10000);
        }
      }
    };

    window.addEventListener('backend:status', handleBackendStatus);
    return () => {
      active = false;
      if (pollTimer) clearInterval(pollTimer);
      window.removeEventListener('backend:status', handleBackendStatus);
    };
  }, [onRecovered]);

  if (!status) return null;

  return (
    <div
      id="backend-recovery-banner"
      role="status"
      aria-live="polite"
      style={{
        position: 'fixed',
        top: '12px',
        left: '50%',
        transform: 'translateX(-50%)',
        zIndex: 9999,
        display: 'flex',
        alignItems: 'center',
        gap: '12px',
        padding: '10px 16px',
        borderRadius: '8px',
        background: 'rgba(15, 23, 42, 0.96)',
        border: '1px solid #f59e0b',
        color: '#fef3c7',
        fontSize: '0.84rem',
        boxShadow: '0 10px 25px rgba(0, 0, 0, 0.45)',
        maxWidth: '92vw',
      }}
    >
      <span style={{ width: '8px', height: '8px', borderRadius: '50%', background: '#f59e0b', flexShrink: 0 }} />
      <span>{status.message}</span>
      <button
        type="button"
        disabled={probing}
        onClick={async () => {
          try {
            setProbing(true);
            await api.system.live({ timeout: 8000, maxRetries: 0 });
            setStatus(null);
            if (onRecovered) onRecovered();
          } catch {
            // keep visible until backend responds
          } finally {
            setProbing(false);
          }
        }}
        style={{
          padding: '4px 10px',
          borderRadius: '6px',
          border: '1px solid #fbbf24',
          background: 'rgba(245, 158, 11, 0.16)',
          color: '#fde68a',
          cursor: probing ? 'wait' : 'pointer',
          fontSize: '0.78rem',
          fontWeight: 600,
          flexShrink: 0,
        }}
      >
        {probing ? 'Checking...' : 'Retry Now'}
      </button>
    </div>
  );
}

// Five primary workspaces
const Dashboard = React.lazy(() => import('./pages/Dashboard'));
const Cameras = React.lazy(() => import('./pages/Cameras'));
const Notifications = React.lazy(() => import('./pages/Notifications'));
const Settings = React.lazy(() => import('./pages/Settings'));
const Help = React.lazy(() => import('./pages/Help'));
const Legal = React.lazy(() => import('./pages/Legal'));

// Authentication
const Login = React.lazy(() => import('./pages/Login'));
const Signup = React.lazy(() => import('./pages/Signup'));
const ForgotPassword = React.lazy(() => import('./pages/ForgotPassword'));
const VerifyEmail = React.lazy(() => import('./pages/VerifyEmail'));

const PageLoader = () => (
  <div style={{ minHeight: '60vh', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: '14px' }}>
    <div style={{ width: '32px', height: '32px', border: '3px solid var(--dv-border-subtle, #1A2436)', borderTopColor: 'var(--dv-cyan-500, #00D2FF)', borderRadius: '50%', animation: 'spin 0.8s linear infinite' }} />
    <span style={{ fontSize: '0.84rem', color: 'var(--dv-text-muted, #64748B)', fontFamily: 'var(--dv-font-mono, monospace)' }}>Loading DeepVision module...</span>
  </div>
);

function parseRoute() {
  const rawHash = window.location.hash.replace(/^#\/?/, '');
  if (rawHash) {
    const [route, queryString] = rawHash.split('?');
    const params = new URLSearchParams(queryString || '');
    const p = (route || 'overview').toLowerCase();
    const paramObj = Object.fromEntries(params.entries());

    // 1. Overview & Dashboard
    if (p === 'overview' || p === 'dashboard') {
      return { page: 'dashboard', params: paramObj };
    }

    // 2. Live Monitoring
    if (p === 'live' || p === 'live-monitoring' || p === 'surveillance' || p === 'monitor' || p === 'live-feeds') {
      return { page: 'cameras', params: { ...paramObj, camera: paramObj.camera || '4' } };
    }

    // 3. Hardware Camera Inventory
    if (p === 'cameras') {
      return { page: 'cameras', params: paramObj };
    }

    if (p === 'camera-preview') {
      const camId = params.get('id') || params.get('camera') || '4';
      return { page: 'cameras', params: { ...paramObj, camera: camId } };
    }

    // 4. Security Events / Alerts
    if (p === 'alerts' || p === 'security-events' || (p === 'security-center' && paramObj.tab === 'alerts')) {
      return { page: 'notifications', params: { ...paramObj, tab: 'incidents', incident: paramObj.incident || paramObj.id || paramObj.alert_id } };
    }

    // 5. Recordings
    if (p === 'recordings' || (p === 'security-center' && paramObj.tab === 'recordings')) {
      return { page: 'notifications', params: { ...paramObj, tab: 'recordings' } };
    }

    // 6. Evidence Vault
    if (p === 'evidence' || (p === 'security-center' && paramObj.tab === 'evidence')) {
      return { page: 'notifications', params: { ...paramObj, tab: 'evidence' } };
    }

    // 7. Incident Cases
    if (p === 'cases' || (p === 'security-center' && paramObj.tab === 'cases')) {
      return { page: 'notifications', params: { ...paramObj, tab: 'cases' } };
    }

    // 8. Notifications
    if (p === 'notifications' || (p === 'security-center' && paramObj.tab === 'notifications')) {
      return { page: 'notifications', params: paramObj };
    }

    // 9. Settings
    if (p === 'settings') {
      return { page: 'settings', params: paramObj };
    }

    // 10. Help & Documentation
    if (p === 'help' || p === 'support') {
      return { page: 'help', params: paramObj };
    }

    return {
      page: p,
      params: paramObj,
    };
  }

  // Parse direct pathname for full URL routes (/overview/, /live/, /cameras/, /alerts/, etc.)
  const path = window.location.pathname.replace(/^\/|\/$/g, '');
  if (path) {
    const parts = path.split('/');
    const p = parts[0].toLowerCase();
    const pathId = parts[1];
    const searchParams = new URLSearchParams(window.location.search);
    const paramObj = Object.fromEntries(searchParams.entries());

    if (p === 'overview' || p === 'dashboard') {
      return { page: 'dashboard', params: paramObj };
    }
    if (p === 'live' || p === 'surveillance' || p === 'monitor') {
      return { page: 'cameras', params: { ...paramObj, camera: paramObj.camera || '4' } };
    }
    if (p === 'cameras') {
      if (parts[1]) {
        return { page: 'cameras', params: { ...paramObj, camera: parts[1] } };
      }
      return { page: 'cameras', params: paramObj };
    }
    if (p === 'alerts' || p === 'security-events') return { page: 'notifications', params: { ...paramObj, tab: 'incidents', incident: paramObj.incident || paramObj.id || paramObj.alert_id || pathId } };
    if (p === 'recordings') return { page: 'notifications', params: { ...paramObj, tab: 'recordings', ...(pathId ? { id: pathId } : {}) } };
    if (p === 'evidence') return { page: 'notifications', params: { ...paramObj, tab: 'evidence', ...(pathId ? { id: pathId } : {}) } };
    if (p === 'cases') return { page: 'notifications', params: { ...paramObj, tab: 'cases', ...(pathId ? { id: pathId } : {}) } };
    if (p === 'notifications') return { page: 'notifications', params: paramObj };
    if (p === 'settings') return { page: 'settings', params: paramObj };
    if (p === 'help') return { page: 'help', params: paramObj };

    return {
      page: p || 'overview',
      params: paramObj,
    };
  }

  return {
    page: 'dashboard',
    params: {},
  };
}

function MainApp() {
  const { isAuthenticated, loading, backendWaking, checkAuth } = useAuth();
  const [{ page: activePage, params: pageParams }, setRoute] = useState(parseRoute);
  const [unverifiedEmail, setUnverifiedEmail] = useState('');
  const [emailDeliveryWarning, setEmailDeliveryWarning] = useState(false);

  useEffect(() => {
    const handleRouteChange = () => {
      const parsed = parseRoute();
      setRoute(parsed);
      const rawHash = (window.location.hash.replace(/^#\/?/, '').split('?')[0] || '').toLowerCase();
      if (['alerts', 'security-events', 'recordings', 'evidence', 'cases', 'security-center', 'live', 'surveillance', 'monitor', 'camera-preview', 'overview'].includes(rawHash)) {
        const query = new URLSearchParams(parsed.params).toString();
        const canonicalHash = `#${parsed.page}${query ? '?' + query : ''}`;
        if (window.location.hash !== canonicalHash) {
          window.history.replaceState(null, '', canonicalHash);
        }
      }
    };
    window.addEventListener('hashchange', handleRouteChange);
    window.addEventListener('popstate', handleRouteChange);
    return () => {
      window.removeEventListener('hashchange', handleRouteChange);
      window.removeEventListener('popstate', handleRouteChange);
    };
  }, []);

  const navigate = (page, params = {}) => {
    let canonicalPage = ['live', 'live-monitoring', 'surveillance', 'monitor', 'camera-preview'].includes(page) ? 'cameras'
      : ['overview', 'dashboard'].includes(page) ? 'dashboard' : page;
    let canonicalParams = params;
    if (['alerts', 'security-events'].includes(page)) { canonicalPage = 'notifications'; canonicalParams = { ...params, tab: 'incidents', incident: params.incident || params.id || params.alert_id }; delete canonicalParams.id; delete canonicalParams.alert_id; }
    if (['recordings', 'evidence', 'cases'].includes(page)) { canonicalPage = 'notifications'; canonicalParams = { ...params, tab: page }; }
    const query = new URLSearchParams(canonicalParams).toString();
    const hash = `#${canonicalPage}${query ? '?' + query : ''}`;
    window.location.hash = hash;
    setRoute({ page: canonicalPage, params: canonicalParams });
  };

  if (loading) {
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          backgroundColor: 'var(--bg-canvas, #090d16)',
          color: 'var(--text-main, #f8fafc)',
          gap: '16px',
        }}
      >
        <div style={{ width: '40px', height: '40px', border: '3px solid var(--border-color, #24324A)', borderTopColor: 'var(--dv-cyan-500, #00E5FF)', borderRadius: '50%', animation: 'spin 1s linear infinite' }}></div>
        <div style={{ fontSize: '0.92rem', color: 'var(--text-main, #f8fafc)', fontWeight: 600 }}>
          {backendWaking ? 'Waking up DeepVision backend server...' : 'Initializing DeepVision SOC...'}
        </div>
        {backendWaking && (
          <div style={{ fontSize: '0.78rem', color: 'var(--text-muted, #94A3B8)', maxWidth: '380px', textAlign: 'center', lineHeight: 1.45 }}>
            Render free-tier instances hibernate after idle periods and may take 15–30 seconds to resume.
          </div>
        )}
      </div>
    );
  }

  // Unauthenticated routing
  if (!isAuthenticated) {
    let unauthContent;
    if (unverifiedEmail) {
      unauthContent = (
        <VerifyEmail
          email={unverifiedEmail}
          deliveryWarning={emailDeliveryWarning}
          onVerified={() => { setUnverifiedEmail(''); checkAuth(); navigate('login'); }}
          onNavigate={(p) => { setUnverifiedEmail(''); setEmailDeliveryWarning(false); navigate(p); }}
        />
      );
    } else if (activePage === 'signup') {
      unauthContent = (
        <Signup
          onNavigate={navigate}
          onSignedUp={(email, deliveryFailed) => {
            setUnverifiedEmail(email);
            setEmailDeliveryWarning(Boolean(deliveryFailed));
          }}
        />
      );
    } else if (activePage === 'forgot-password' || activePage === 'reset-password') {
      unauthContent = <ForgotPassword onNavigate={navigate} />;
    } else if (activePage === 'privacy' || activePage === 'terms' || activePage === 'legal') {
      unauthContent = (
        <div style={{ minHeight: '100vh', background: 'var(--bg-canvas)', padding: '2rem 1rem' }}>
          <div style={{ maxWidth: '960px', margin: '0 auto 1.5rem auto' }}>
            <button
              type="button"
              onClick={() => navigate('login')}
              className="btn btn-secondary btn-sm"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              &larr; Back to Login
            </button>
          </div>
          <Legal initialTab={activePage === 'terms' ? 'terms' : 'privacy'} onNavigate={navigate} />
        </div>
      );
    } else {
      unauthContent = (
        <Login
          onNavigate={navigate}
          onNeedsVerification={(email) => setUnverifiedEmail(email)}
        />
      );
    }
    return (
      <React.Suspense fallback={<PageLoader />}>
        {unauthContent}
      </React.Suspense>
    );
  }

  // Legacy live routes resolve into the unified Cameras workspace.
  const renderActivePage = () => {
    switch (activePage) {
      case 'dashboard':
      case 'overview':
        return <Dashboard onNavigate={navigate} />;

      case 'live':
      case 'surveillance':
      case 'monitor':
      case 'camera-preview':
        return (
          <Cameras
            initialCameraId={pageParams.camera || pageParams.id || 4}
            pageParams={pageParams}
            onNavigate={navigate}
          />
        );

      case 'cameras':
        return <Cameras initialCameraId={pageParams.camera} pageParams={pageParams} onNavigate={navigate} />;

      case 'notifications':
        return <Notifications onNavigate={navigate} pageParams={pageParams} />;

      case 'settings':
        return <Settings onNavigate={navigate} initialSection={pageParams.section || ''} />;

      case 'profile':
        return <Settings onNavigate={navigate} initialSection="account" />;

      case 'help':
      case 'support':
        return <Help onNavigate={navigate} />;

      case 'privacy':
      case 'terms':
      case 'legal':
        return <Legal initialTab={activePage === 'terms' ? 'terms' : 'privacy'} onNavigate={navigate} />;

      default:
        return <Dashboard onNavigate={navigate} />;
    }
  };

  return (
    <AppLayout
      activePage={activePage}
      pageParams={pageParams}
      setActivePage={navigate}
    >
      <ErrorBoundary onReset={() => navigate('overview')}>
        <React.Suspense fallback={<PageLoader />}>
          {renderActivePage()}
        </React.Suspense>
      </ErrorBoundary>
    </AppLayout>
  );
}

export default function App() {
  return (
    <LanguageProvider>
      <AuthProvider>
        <ToastProvider>
          <BackendStatusBanner />
          <MainApp />
        </ToastProvider>
      </AuthProvider>
    </LanguageProvider>
  );
}
