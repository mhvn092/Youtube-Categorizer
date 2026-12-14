import React from 'react';
import { Loader2, CheckCircle2, AlertCircle, X, Sparkles, StopCircle } from 'lucide-react';

export default function ProcessingToast({ status, onClose }) {
  if (!status || !status.message) return null;

  const isSuccess = status.type === 'success';
  const isError = status.type === 'error';
  const isActive = status.active;
  const progress = status.progress;

  return (
    <div
      className="animate-fade-in"
      style={{
        position: 'fixed',
        bottom: '24px',
        right: '24px',
        zIndex: 2000,
        minWidth: '340px',
        maxWidth: '480px',
        background: 'rgba(15, 23, 42, 0.92)',
        backdropFilter: 'blur(16px)',
        WebkitBackdropFilter: 'blur(16px)',
        border: `1px solid ${isSuccess ? 'rgba(52, 211, 153, 0.4)' : isError ? 'rgba(244, 63, 94, 0.4)' : 'rgba(168, 85, 247, 0.45)'}`,
        boxShadow: `0 12px 36px rgba(0, 0, 0, 0.6), 0 0 20px ${isSuccess ? 'rgba(52, 211, 153, 0.2)' : isError ? 'rgba(244, 63, 94, 0.2)' : 'rgba(168, 85, 247, 0.3)'}`,
        borderRadius: '12px',
        padding: '16px 20px',
        color: '#ffffff'
      }}
    >
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: '12px' }}>
        {/* Icon */}
        <div style={{ flexShrink: 0, marginTop: '2px', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          {isActive ? (
            <Loader2 size={22} color="#c084fc" className="spin" style={{ animation: 'spin 1s linear infinite' }} />
          ) : isSuccess ? (
            <CheckCircle2 size={22} color="#34d399" />
          ) : isError ? (
            <AlertCircle size={22} color="#fb7185" />
          ) : (
            <Sparkles size={22} color="#c084fc" />
          )}
        </div>

        {/* Message & Title */}
        <div style={{ flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px' }}>
            <p style={{ fontSize: '0.875rem', fontWeight: 600, color: '#f8fafc', margin: 0 }}>
              {isActive ? 'Processing in Background...' : isSuccess ? 'Completed' : 'Status Alert'}
            </p>
            {isActive && status.onCancel && (
              <button
                onClick={status.onCancel}
                style={{
                  background: 'rgba(244, 63, 94, 0.15)',
                  border: '1px solid rgba(244, 63, 94, 0.3)',
                  borderRadius: '4px',
                  color: '#fb7185',
                  padding: '2px 8px',
                  fontSize: '0.72rem',
                  fontWeight: 600,
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '4px'
                }}
                title="Cancel ongoing job"
              >
                <StopCircle size={12} /> Cancel
              </button>
            )}
          </div>
          <p style={{ fontSize: '0.8rem', color: isSuccess ? '#a7f3d0' : isError ? '#fecdd3' : '#e9d5ff', margin: '4px 0 0 0', lineHeight: 1.35 }}>
            {status.message}
          </p>

          {/* Progress Bar & Details if active job with progress */}
          {isActive && progress && (
            <div style={{ marginTop: '10px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: 'var(--text-muted)', marginBottom: '4px' }}>
                <span>
                  {progress.current} of {progress.total} videos
                  {progress.failed > 0 && <span style={{ color: '#fb7185', marginLeft: '6px' }}>({progress.failed} failed)</span>}
                </span>
                <span style={{ fontWeight: 600, color: '#c084fc' }}>{progress.percentage}%</span>
              </div>
              
              <div style={{ width: '100%', height: '6px', background: 'rgba(255, 255, 255, 0.1)', borderRadius: '999px', overflow: 'hidden' }}>
                <div
                  style={{
                    width: `${progress.percentage}%`,
                    height: '100%',
                    background: 'linear-gradient(90deg, #6366f1 0%, #a855f7 50%, #34d399 100%)',
                    borderRadius: '999px',
                    transition: 'width 0.3s ease'
                  }}
                />
              </div>

              {progress.currentVideo && (
                <p style={{ fontSize: '0.7rem', color: 'var(--text-dim)', margin: '4px 0 0 0', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  Current: {progress.currentVideo}
                </p>
              )}
            </div>
          )}
        </div>

        {/* Close button */}
        <button
          onClick={onClose}
          style={{
            background: 'transparent',
            border: 'none',
            color: 'var(--text-muted)',
            cursor: 'pointer',
            padding: '2px',
            display: 'flex',
            alignItems: 'center',
            marginTop: '2px'
          }}
        >
          <X size={16} />
        </button>
      </div>
    </div>
  );
}
