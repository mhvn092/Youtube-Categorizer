import React, { useState } from 'react';
import {
  Radio, RefreshCw, AlertTriangle, CheckCircle2, Loader2, Sparkles,
  FileText, ExternalLink, ChevronLeft, ChevronRight, BookmarkCheck, Clock, Eye, X
} from 'lucide-react';

const PAGE_SIZE = 50;

function formatPublishedAt(isoStr) {
  if (!isoStr) return '';
  const parsed = new Date(isoStr);
  if (Number.isNaN(parsed.getTime())) return isoStr;
  const diffMs = Date.now() - parsed.getTime();
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffHours / 24);
  let rel = '';
  if (diffHours >= 0 && diffHours < 1) {
    rel = `${Math.max(1, Math.floor(diffMs / 60000))}m ago`;
  } else if (diffHours >= 1 && diffHours < 24) {
    rel = `${diffHours}h ago`;
  } else if (diffDays >= 1 && diffDays < 14) {
    rel = `${diffDays}d ago`;
  }
  const exact = parsed.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
  return rel ? `${rel} (${exact})` : exact;
}

export default function SubscriptionsView({
  channels,
  feedVideos,
  checkpoint,
  showSeen,
  onSyncAllFeeds,
  onProcessFeed,
  onSetCheckpoint,
  onClearCheckpoint,
  onToggleShowSeen,
  onSelectTakeaways,
}) {
  const [syncingAll, setSyncingAll] = useState(false);
  const [startingAi, setStartingAi] = useState(false);
  const [page, setPage] = useState(1);

  const pendingCount = (feedVideos || []).filter(
    (v) => !v.category || v.category === 'Uncategorized' || v.status === 'failed'
  ).length;

  const totalPages = Math.max(1, Math.ceil((feedVideos?.length || 0) / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pagedFeedVideos = (feedVideos || []).slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  const handleSyncAll = async () => {
    setSyncingAll(true);
    setPage(1);
    await onSyncAllFeeds();
    setSyncingAll(false);
  };

  const handleProcessPending = async () => {
    if (!onProcessFeed) return;
    setStartingAi(true);
    await onProcessFeed();
    setStartingAi(false);
  };

  return (
    <div style={{ maxWidth: '1200px', margin: '0 auto' }}>

      {/* Subscriptions Header & Actions */}
      <div className="glass-panel" style={{ padding: '24px', marginBottom: '16px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <Radio size={26} color="#818cf8" />
          <div>
            <h2 style={{ fontSize: '1.25rem', fontWeight: 700 }}>Subscriptions Feed (Chronological)</h2>
            <p style={{ fontSize: '0.85rem', color: 'var(--text-muted)', marginTop: '2px' }}>
              Ordered newest-first across all channels like YouTube. Sync fetches RSS feeds instantly without slow voice downloads.
            </p>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
          {pendingCount > 0 && onProcessFeed && (
            <button
              className="btn-secondary"
              onClick={handleProcessPending}
              disabled={startingAi}
              style={{
                background: 'rgba(168, 85, 247, 0.18)',
                borderColor: 'rgba(168, 85, 247, 0.4)',
                color: '#e9d5ff'
              }}
              title="Runs Gemma AI triage in the background without Faster-Whisper audio downloads"
            >
              {startingAi ? (
                <><Loader2 size={15} className="spin" style={{ animation: 'spin 1s linear infinite' }} /> Starting...</>
              ) : (
                <><Sparkles size={15} /> Analyze Pending with AI ({pendingCount})</>
              )}
            </button>
          )}

          <button className="btn-primary" onClick={handleSyncAll} disabled={syncingAll} style={{ background: 'linear-gradient(135deg, #6366f1 0%, #a855f7 100%)' }}>
            {syncingAll ? (
              <><Loader2 size={16} className="spin" style={{ animation: 'spin 1s linear infinite' }} /> Syncing RSS Feeds...</>
            ) : (
              <><RefreshCw size={16} /> Sync All Subscription Feeds</>
            )}
          </button>
        </div>
      </div>

      {/* Persistent Checkpoint Status Bar */}
      <div
        className="glass-panel"
        style={{
          padding: '12px 20px',
          marginBottom: '20px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '12px',
          borderColor: checkpoint ? 'rgba(16, 185, 129, 0.35)' : 'var(--border-color)',
          background: checkpoint ? 'rgba(16, 185, 129, 0.08)' : undefined
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', fontSize: '0.84rem' }}>
          <BookmarkCheck size={17} color={checkpoint ? '#34d399' : '#94a3b8'} />
          {checkpoint ? (
            <span style={{ color: '#d1fae5' }}>
              <strong>Checkpoint active:</strong> You&apos;ve seen up to{' '}
              <span style={{ color: '#fff', fontWeight: 600 }}>&ldquo;{checkpoint.title}&rdquo;</span>{' '}
              ({formatPublishedAt(checkpoint.published_at)}). Showing &amp; syncing newer uploads only.
            </span>
          ) : (
            <span style={{ color: 'var(--text-muted)' }}>
              No checkpoint set. Click <strong>Seen Up To Here</strong> on any video below to mark your spot for future Syncs.
            </span>
          )}
        </div>

        {checkpoint && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <button
              className="btn-secondary"
              onClick={onToggleShowSeen}
              style={{ padding: '5px 10px', fontSize: '0.78rem' }}
            >
              <Eye size={13} /> {showSeen ? 'Hide Older (Seen)' : 'Show Older / Seen'}
            </button>
            <button
              className="btn-secondary"
              onClick={onClearCheckpoint}
              style={{
                padding: '5px 10px',
                fontSize: '0.78rem',
                color: '#fda4af',
                borderColor: 'rgba(244, 63, 94, 0.35)'
              }}
            >
              <X size={13} /> Clear Checkpoint
            </button>
          </div>
        )}
      </div>

      {/* Subscription Feed Matrix */}
      <div className="glass-panel" style={{ padding: 0, overflow: 'hidden', marginBottom: '32px' }}>
        <div style={{ padding: '16px 20px', borderBottom: '1px solid var(--border-color)', background: 'rgba(0,0,0,0.2)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h3 style={{ fontSize: '1rem', fontWeight: 600 }}>Latest Subscription Uploads</h3>
          <span style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>{feedVideos?.length || 0} videos shown</span>
        </div>

        {!feedVideos || feedVideos.length === 0 ? (
          <div style={{ padding: '50px 20px', textAlign: 'center', color: 'var(--text-muted)' }}>
            <Sparkles size={32} style={{ margin: '0 auto 8px' }} />
            <p style={{ fontSize: '0.9rem' }}>
              {checkpoint && !showSeen
                ? 'You are all caught up! No newer subscription videos past your checkpoint.'
                : 'No subscription feed videos yet. Click "Sync All Subscription Feeds" above or Auto-Sync your YouTube account.'}
            </p>
          </div>
        ) : (
          <>
          <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: '0.875rem' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid var(--border-color)', color: 'var(--text-muted)', fontSize: '0.75rem', textTransform: 'uppercase' }}>
                <th style={{ padding: '14px 20px' }}>Video / Channel / Published</th>
                <th style={{ padding: '14px 16px' }}>Category</th>
                <th style={{ padding: '14px 16px' }}>Priority</th>
                <th style={{ padding: '14px 16px' }}>Summary</th>
                <th style={{ padding: '14px 16px' }}>Why Skip?</th>
                <th style={{ padding: '14px 20px', textAlign: 'right' }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {pagedFeedVideos.map((v) => {
                const priorityClass = `priority-${(v.priority || 'mid').toLowerCase().replace(/\s+/g, '_')}`;
                const pubLabel = formatPublishedAt(v.published_at || v.created_at);
                const isCheckpointVideo = checkpoint && checkpoint.video_id === v.id;
                return (
                  <tr
                    key={v.id}
                    style={{
                      borderBottom: '1px solid var(--border-color)',
                      background: isCheckpointVideo ? 'rgba(16, 185, 129, 0.08)' : undefined
                    }}
                  >
                    <td style={{ padding: '16px 20px', maxWidth: '310px' }}>
                      <div style={{ display: 'flex', gap: '10px', alignItems: 'flex-start' }}>
                        <img src={v.thumbnail} alt={v.title} style={{ width: '74px', height: '42px', objectFit: 'cover', borderRadius: '6px' }} />
                        <div>
                          <a href={v.url} target="_blank" rel="noreferrer" style={{ color: '#fff', fontWeight: 600, textDecoration: 'none', display: 'flex', alignItems: 'center', gap: '4px' }}>
                            {v.title} <ExternalLink size={12} color="var(--text-muted)" />
                          </a>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginTop: '3px' }}>
                            <span style={{ fontSize: '0.78rem', color: '#818cf8' }}>{v.channel}</span>
                            {pubLabel && (
                              <span style={{ fontSize: '0.74rem', color: 'var(--text-muted)', display: 'inline-flex', alignItems: 'center', gap: '3px' }}>
                                <Clock size={11} /> {pubLabel}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td style={{ padding: '16px 16px', whiteSpace: 'nowrap' }}>
                      <span className="badge-category">{v.category || 'Uncategorized'}</span>
                    </td>
                    <td style={{ padding: '16px 16px', whiteSpace: 'nowrap' }}>
                      <span className={`badge-priority ${priorityClass}`}>{v.priority || 'mid'}</span>
                    </td>
                    <td style={{ padding: '16px 16px', maxWidth: '280px' }}>
                      <p style={{ color: 'var(--text-main)', fontSize: '0.85rem' }}>
                        {v.summary || <span style={{ color: 'var(--text-dim)', fontStyle: 'italic' }}>Pending AI analysis</span>}
                      </p>
                    </td>
                    <td style={{ padding: '16px 16px', maxWidth: '200px' }}>
                      {v.why_skip && v.why_skip.toLowerCase() !== 'none' ? (
                        <span style={{ color: '#fb7185', fontSize: '0.78rem', background: 'rgba(244, 63, 94, 0.1)', padding: '4px 8px', borderRadius: '4px', border: '1px solid rgba(244, 63, 94, 0.2)', display: 'inline-block' }}>
                          {v.why_skip}
                        </span>
                      ) : (
                        <span style={{ fontSize: '0.78rem', color: 'var(--text-dim)' }}>None</span>
                      )}
                    </td>
                    <td style={{ padding: '16px 20px', textAlign: 'right', whiteSpace: 'nowrap' }}>
                      <div style={{ display: 'inline-flex', gap: '6px', alignItems: 'center' }}>
                        {onSetCheckpoint && (
                          <button
                            className="btn-secondary"
                            onClick={() => onSetCheckpoint(v)}
                            title="Store checkpoint here: hide this and older videos on Sync"
                            style={{
                              padding: '6px 9px',
                              fontSize: '0.76rem',
                              background: isCheckpointVideo ? 'rgba(16, 185, 129, 0.2)' : 'rgba(16, 185, 129, 0.1)',
                              borderColor: 'rgba(16, 185, 129, 0.3)',
                              color: '#6ee7b7'
                            }}
                          >
                            <BookmarkCheck size={13} /> {isCheckpointVideo ? 'Checkpoint' : 'Seen Up Here'}
                          </button>
                        )}
                        <button className="btn-secondary" onClick={() => onSelectTakeaways(v)} style={{ padding: '6px 10px', fontSize: '0.78rem', background: 'rgba(99, 102, 241, 0.15)', borderColor: 'rgba(99, 102, 241, 0.3)', color: '#a5b4fc' }}>
                          <FileText size={14} /> Takeaways
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {totalPages > 1 && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 20px', borderTop: '1px solid var(--border-color)', background: 'rgba(0,0,0,0.2)', fontSize: '0.82rem', color: 'var(--text-muted)' }}>
              <span>
                Showing {(safePage - 1) * PAGE_SIZE + 1}–{Math.min(safePage * PAGE_SIZE, feedVideos.length)} of {feedVideos.length} videos
              </span>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <button className="btn-secondary" onClick={() => setPage(p => Math.max(1, p - 1))} disabled={safePage <= 1} style={{ padding: '5px 10px', fontSize: '0.78rem' }}>
                  <ChevronLeft size={14} /> Prev
                </button>
                <span>Page {safePage} / {totalPages}</span>
                <button className="btn-secondary" onClick={() => setPage(p => Math.min(totalPages, p + 1))} disabled={safePage >= totalPages} style={{ padding: '5px 10px', fontSize: '0.78rem' }}>
                  Next <ChevronRight size={14} />
                </button>
              </div>
            </div>
          )}
          </>
        )}
      </div>

      {/* Channel Unsubscribe Analytics */}
      <div className="glass-panel" style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: '16px 20px', borderBottom: '1px solid var(--border-color)', background: 'rgba(0,0,0,0.2)' }}>
          <h3 style={{ fontSize: '1rem', fontWeight: 600 }}>Subscribed Channels Analytics & Unsubscribe Advisor</h3>
        </div>

        {channels.length === 0 ? (
          <div style={{ padding: '30px 20px', textAlign: 'center', color: 'var(--text-muted)' }}>
            <p style={{ fontSize: '0.85rem' }}>No channels listed yet.</p>
          </div>
        ) : (
          <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: '0.875rem' }}>
            <thead>
              <tr style={{ borderBottom: '1px solid var(--border-color)', color: 'var(--text-muted)', fontSize: '0.75rem', textTransform: 'uppercase' }}>
                <th style={{ padding: '14px 20px' }}>Channel Name</th>
                <th style={{ padding: '14px 16px' }}>Total Scanned</th>
                <th style={{ padding: '14px 16px' }}>Skipped Count</th>
                <th style={{ padding: '14px 16px' }}>Skip Ratio %</th>
                <th style={{ padding: '14px 20px', textAlign: 'right' }}>AI Recommendation</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((ch, idx) => (
                <tr key={idx} style={{ borderBottom: '1px solid var(--border-color)' }}>
                  <td style={{ padding: '16px 20px', fontWeight: 600, color: '#ffffff' }}>{ch.channel}</td>
                  <td style={{ padding: '16px 16px' }}>{ch.total_videos} videos</td>
                  <td style={{ padding: '16px 16px', color: ch.skip_videos > 0 ? '#fb7185' : 'var(--text-muted)' }}>{ch.skip_videos} videos</td>
                  <td style={{ padding: '16px 16px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <div style={{ flex: 1, height: '6px', background: 'rgba(255,255,255,0.1)', borderRadius: '3px', width: '80px', overflow: 'hidden' }}>
                        <div style={{ height: '100%', width: `${ch.skip_ratio_percent}%`, background: ch.skip_ratio_percent >= 70 ? '#f43f5e' : '#10b981' }} />
                      </div>
                      <span>{ch.skip_ratio_percent}%</span>
                    </div>
                  </td>
                  <td style={{ padding: '16px 20px', textAlign: 'right' }}>
                    {ch.recommend_unsubscribe ? (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', color: '#fb7185', background: 'rgba(244, 63, 94, 0.15)', border: '1px solid rgba(244, 63, 94, 0.3)', padding: '4px 10px', borderRadius: 'var(--radius-full)', fontSize: '0.75rem', fontWeight: 700 }}>
                        <AlertTriangle size={14} /> Recommend Unsubscribe
                      </span>
                    ) : (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', color: '#34d399', background: 'rgba(16, 185, 129, 0.15)', border: '1px solid rgba(16, 185, 129, 0.3)', padding: '4px 10px', borderRadius: 'var(--radius-full)', fontSize: '0.75rem', fontWeight: 600 }}>
                        <CheckCircle2 size={14} /> High Value Content
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

      </div>

    </div>
  );
}
