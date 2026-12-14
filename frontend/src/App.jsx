import React, { useState, useEffect, useRef } from 'react';
import Navbar from './components/Navbar';
import TriageTable from './components/TriageTable';
import IngestModal from './components/IngestModal';
import TakeawayDrawer from './components/TakeawayDrawer';
import FeedbackModal from './components/FeedbackModal';
import MemoryTuner from './components/MemoryTuner';
import SubscriptionsView from './components/SubscriptionsView';
import ApiKeyModal from './components/ApiKeyModal';
import PlaylistsView from './components/PlaylistsView';
import PlaylistDetailPage from './components/PlaylistDetailPage';
import ProcessingToast from './components/ProcessingToast';

const API_BASE = import.meta.env.VITE_API_BASE || 'http://localhost:8000/api';

export default function App() {
  const [activeTab, setActiveTab] = useState('playlists');
  const [videos, setVideos] = useState([]);
  const [playlists, setPlaylists] = useState([]);
  const [selectedPlaylistId, setSelectedPlaylistId] = useState(null);
  const [playlistDetail, setPlaylistDetail] = useState(null);
  const [userProfile, setUserProfile] = useState({});
  const [channels, setChannels] = useState([]);
  const [feedVideos, setFeedVideos] = useState([]);
  const [subscriptionCheckpoint, setSubscriptionCheckpoint] = useState(null);
  const [showSeenSubscriptions, setShowSeenSubscriptions] = useState(false);
  const [systemStatus, setSystemStatus] = useState(null);

  // Status Toast State
  const [processingStatus, setProcessingStatus] = useState(null);
  const jobIntervalsRef = useRef({});
  const selectedPlaylistIdRef = useRef(null);
  const showSeenSubscriptionsRef = useRef(false);
  const trackJobRef = useRef(null);

  useEffect(() => {
    selectedPlaylistIdRef.current = selectedPlaylistId;
  }, [selectedPlaylistId]);

  useEffect(() => {
    const intervals = jobIntervalsRef.current;
    return () => {
      Object.values(intervals).forEach(clearInterval);
    };
  }, []);

  // Modals state
  const [isIngestOpen, setIsIngestOpen] = useState(false);
  const [isApiKeyOpen, setIsApiKeyOpen] = useState(false);
  const [selectedTakeawaysVideo, setSelectedTakeawaysVideo] = useState(null);
  const [feedbackConfig, setFeedbackConfig] = useState({ video: null, mode: 'thought' });

  // Helper for auto-dismissing completed toasts
  const setCompletedToast = (message, type = 'success') => {
    setProcessingStatus({ active: false, message, type });
    setTimeout(() => {
      setProcessingStatus((prev) => (prev && !prev.active ? null : prev));
    }, 4500);
  };

  // Load initial data
  const fetchData = async (includeSeenOverride = null) => {
    const includeSeen = includeSeenOverride !== null ? includeSeenOverride : showSeenSubscriptionsRef.current;
    try {
      const [vRes, plRes, pRes, cRes, fRes, cpRes, sRes] = await Promise.all([
        fetch(`${API_BASE}/videos`),
        fetch(`${API_BASE}/playlists`),
        fetch(`${API_BASE}/profile`),
        fetch(`${API_BASE}/subscriptions/channels`),
        fetch(`${API_BASE}/subscriptions/feed?include_seen=${includeSeen}`),
        fetch(`${API_BASE}/subscriptions/checkpoint`),
        fetch(`${API_BASE}/profile/status`)
      ]);

      if (vRes.ok) setVideos(await vRes.json());
      if (plRes.ok) setPlaylists(await plRes.json());
      if (pRes.ok) setUserProfile(await pRes.json());
      if (cRes.ok) setChannels(await cRes.json());
      if (fRes.ok) setFeedVideos(await fRes.json());
      if (cpRes.ok) {
        const cpData = await cpRes.json();
        setSubscriptionCheckpoint(cpData.checkpoint || null);
      }
      if (sRes.ok) setSystemStatus(await sRes.json());
    } catch (err) {
      console.error("Failed fetching app data:", err);
    }
  };

  const fetchPlaylistDetail = async (id) => {
    try {
      const res = await fetch(`${API_BASE}/playlists/${id}`);
      if (res.ok) {
        const data = await res.json();
        if (selectedPlaylistIdRef.current === id) {
          setPlaylistDetail(data);
        }
      }
    } catch (err) {
      console.error("Failed fetching playlist detail:", err);
    }
  };

  const trackJob = (jobId, { onComplete } = {}) => {
    if (jobIntervalsRef.current[jobId]) return;

    const pollInterval = setInterval(async () => {
      try {
        const res = await fetch(`${API_BASE}/jobs/${jobId}`);
        if (!res.ok) {
          clearInterval(pollInterval);
          delete jobIntervalsRef.current[jobId];
          return;
        }
        const job = await res.json();

        if (job.status === 'running') {
          setProcessingStatus({
            active: true,
            jobId,
            message: `${job.title}: ${job.completed + job.failed} of ${job.total} (${job.percentage}%)`,
            progress: {
              current: job.completed + job.failed,
              total: job.total,
              percentage: job.percentage,
              failed: job.failed,
              currentVideo: job.current_video
            },
            onCancel: async () => {
              try {
                await fetch(`${API_BASE}/jobs/${jobId}/cancel`, { method: 'POST' });
              } catch (err) {
                console.error("Cancel job error:", err);
              }
            },
            type: 'info'
          });
        } else if (job.status === 'completed' || job.status === 'cancelled') {
          clearInterval(pollInterval);
          delete jobIntervalsRef.current[jobId];
          await fetchData();
          if (selectedPlaylistIdRef.current) {
            await fetchPlaylistDetail(selectedPlaylistIdRef.current);
          }
          if (job.status === 'completed') {
            const failMsg = job.failed > 0 ? ` (${job.failed} failed)` : '';
            setCompletedToast(`Completed: ${job.completed} video(s) processed${failMsg}!`, job.failed > 0 ? 'info' : 'success');
          } else {
            setCompletedToast(`Job was cancelled (${job.completed} finished).`, 'info');
          }
          if (onComplete) onComplete(job);
        } else if (job.status === 'failed') {
          clearInterval(pollInterval);
          delete jobIntervalsRef.current[jobId];
          setCompletedToast(`Job failed: ${job.errors?.[0]?.error || 'Unknown error'}`, 'error');
        }
      } catch (err) {
        console.error("Poll job error:", err);
      }
    }, 1200);

    jobIntervalsRef.current[jobId] = pollInterval;
  };
  trackJobRef.current = trackJob;

  useEffect(() => {
    fetchData();
    fetch(`${API_BASE}/jobs/active`)
      .then((res) => (res.ok ? res.json() : []))
      .then((activeJobs) => {
        if (Array.isArray(activeJobs) && activeJobs.length > 0 && trackJobRef.current) {
          trackJobRef.current(activeJobs[0].id);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (selectedPlaylistId) {
      setPlaylistDetail(null);
      fetchPlaylistDetail(selectedPlaylistId);
    } else {
      setPlaylistDetail(null);
    }
  }, [selectedPlaylistId]);

  // Handlers
  const handleRetryVideo = async (videoId) => {
    setProcessingStatus({ active: true, message: "Re-extracting video metadata & transcript...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/videos/${videoId}/retry`, { method: 'POST' });
      if (res.ok) {
        await fetchData();
        if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
        setCompletedToast("Video re-analyzed successfully!");
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to retry video", "error");
      }
    } catch (e) {
      console.error("Retry video failed:", e);
      setCompletedToast("Error retrying video", "error");
    }
  };

  const handleRetryAllPlaceholders = async () => {
    setProcessingStatus({ active: true, message: "Re-analyzing all placeholder videos using cookies...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/videos/retry-placeholders`, { method: 'POST' });
      if (res.ok) {
        const data = await res.json();
        await fetchData();
        if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
        setCompletedToast(`Re-analyzed ${data.reprocessed_count} video(s)!`);
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to re-analyze placeholders", "error");
      }
    } catch (e) {
      console.error("Retry all placeholders failed:", e);
      setCompletedToast("Error re-analyzing placeholders", "error");
    }
  };

  const handleSyncAllFeeds = async () => {
    setProcessingStatus({ active: true, message: "Syncing subscription RSS feeds in chronological order...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/subscriptions/sync-all-feeds`, {
        method: 'POST'
      });
      if (res.ok) {
        const data = await res.json();
        await fetchData();
        const skippedNote = data.skipped_before_checkpoint ? ` (${data.skipped_before_checkpoint} older than checkpoint hidden)` : '';
        const pendingNote = data.pending_ai_count ? ` — ${data.pending_ai_count} ready for AI analysis` : '';
        setCompletedToast(`Synced ${data.synced_count ?? 0} video(s) chronologically${skippedNote}${pendingNote}.`);
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Sync feeds failed", "error");
      }
    } catch (e) {
      console.error("Sync feeds failed:", e);
      setCompletedToast("Sync feeds failed", "error");
    }
  };

  const handleProcessSubscriptionFeed = async () => {
    setProcessingStatus({ active: true, message: "Starting background AI triage for pending feed videos...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/subscriptions/process`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          include_seen: showSeenSubscriptionsRef.current,
          skip_whisper: true,
          limit: 25
        })
      });
      if (res.ok) {
        const data = await res.json();
        if (data.status === 'noop' || !data.job_id) {
          setCompletedToast(data.message || "No pending subscription videos to analyze.");
          return;
        }
        setProcessingStatus({
          active: true,
          message: data.message || `Analyzing ${data.total} subscription videos in background...`,
          type: "info",
          progress: 0,
          completed: 0,
          total: data.total,
          jobId: data.job_id
        });
        trackJob(data.job_id, { onComplete: () => fetchData() });
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to start background feed analysis", "error");
      }
    } catch (e) {
      console.error("Process subscription feed error:", e);
      setCompletedToast("Failed to start background feed analysis", "error");
    }
  };

  const handleSetSubscriptionCheckpoint = async (video) => {
    try {
      const res = await fetch(`${API_BASE}/subscriptions/checkpoint`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_id: video.id, published_at: video.published_at || '' })
      });
      if (res.ok) {
        await fetchData();
        setCompletedToast(`Checkpoint saved at "${video.title}" — showing newer uploads only.`);
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to save checkpoint", "error");
      }
    } catch (e) {
      console.error("Set checkpoint failed:", e);
      setCompletedToast("Failed to save checkpoint", "error");
    }
  };

  const handleClearSubscriptionCheckpoint = async () => {
    try {
      const res = await fetch(`${API_BASE}/subscriptions/checkpoint`, { method: 'DELETE' });
      if (res.ok) {
        setShowSeenSubscriptions(false);
        showSeenSubscriptionsRef.current = false;
        await fetchData(false);
        setCompletedToast("Subscription checkpoint cleared.");
      }
    } catch (e) {
      console.error("Clear checkpoint failed:", e);
      setCompletedToast("Failed to clear checkpoint", "error");
    }
  };

  const handleToggleShowSeenSubscriptions = async () => {
    const nextVal = !showSeenSubscriptionsRef.current;
    showSeenSubscriptionsRef.current = nextVal;
    setShowSeenSubscriptions(nextVal);
    await fetchData(nextVal);
  };

  const handleAutoSyncAccount = async (apiKey, accessToken, channelHandle) => {
    setProcessingStatus({ active: true, message: "Auto-syncing YouTube playlists & subscriptions...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/playlists/sync-account`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key: apiKey, access_token: accessToken, channel_handle_or_url: channelHandle })
      });
      if (res.ok) {
        const data = await res.json();
        await fetchData();
        setCompletedToast(`Synced ${data.playlists_synced} playlist(s) and ${data.subscriptions_synced} channel(s)!`);
        return data;
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Account auto-sync failed", "error");
      }
    } catch (e) {
      console.error("Account auto-sync error:", e);
      setCompletedToast("Account auto-sync error", "error");
    }
    return null;
  };

  const handleFetchPlaylist = async (urlOrId) => {
    setProcessingStatus({ active: true, message: "Fetching YouTube playlist data...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/playlists/fetch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ playlist_url_or_id: urlOrId })
      });
      if (res.ok) {
        await fetchData();
        setCompletedToast("Playlist fetched successfully!");
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Fetch playlist failed", "error");
      }
    } catch (e) {
      console.error("Fetch playlist error:", e);
      setCompletedToast("Fetch playlist failed", "error");
    }
  };

  const handleProcessPlaylist = async (playlistId) => {
    setProcessingStatus({ active: true, message: "Starting playlist processing job...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/playlists/${playlistId}/process`, {
        method: 'POST'
      });
      if (res.ok) {
        const data = await res.json();
        if (data.job_id) {
          trackJob(data.job_id);
        } else {
          await fetchData();
          if (selectedPlaylistId === playlistId) {
            await fetchPlaylistDetail(playlistId);
          }
          setCompletedToast(data.message || `Processed playlist video(s)!`);
        }
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Process playlist failed", "error");
      }
    } catch (e) {
      console.error("Process playlist error:", e);
      setCompletedToast("Process playlist failed", "error");
    }
  };

  const handleBatchMetadata = async (videoIds) => {
    if (!videoIds || !videoIds.length) return;
    setProcessingStatus({ active: true, message: `Fetching metadata for ${videoIds.length} video(s)...`, type: "info" });
    try {
      const res = await fetch(`${API_BASE}/videos/batch-metadata`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_ids: videoIds })
      });
      if (res.ok) {
        const data = await res.json();
        if (data.job_id) {
          trackJob(data.job_id);
        } else {
          await fetchData();
          if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
          setCompletedToast(`Updated metadata for ${videoIds.length} video(s)!`);
        }
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to fetch metadata", "error");
      }
    } catch (e) {
      console.error("Batch metadata error:", e);
      setCompletedToast("Failed to fetch metadata", "error");
    }
  };

  const handleBatchProcessVideos = async (videoIds) => {
    if (!videoIds || !videoIds.length) return;
    setProcessingStatus({ active: true, message: `Starting AI triage for ${videoIds.length} video(s)...`, type: "info" });
    try {
      const res = await fetch(`${API_BASE}/videos/batch-process`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_ids: videoIds })
      });
      if (res.ok) {
        const data = await res.json();
        if (data.job_id) {
          trackJob(data.job_id);
        } else {
          await fetchData();
          if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
          setCompletedToast(`Processed ${videoIds.length} video(s)!`);
        }
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to start AI processing", "error");
      }
    } catch (e) {
      console.error("Batch process error:", e);
      setCompletedToast("Failed to start AI processing", "error");
    }
  };

  const handleBatchDeletePlaylistItems = async (playlistId, videoIds) => {
    try {
      const res = await fetch(`${API_BASE}/playlists/${playlistId}/items`, {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ playlist_id: playlistId, video_ids: videoIds })
      });
      if (res.ok) {
        const data = await res.json();
        await fetchData();
        if (selectedPlaylistId === playlistId) {
          await fetchPlaylistDetail(playlistId);
        }
        if (data.failed_api_video_ids && data.failed_api_video_ids.length > 0) {
          setCompletedToast(
            `Removed ${data.deleted_count} item(s), but ${data.failed_api_video_ids.length} failed on YouTube API (check OAuth token).`,
            "error"
          );
        } else {
          setCompletedToast(`Removed ${data.deleted_count} video(s) from playlist.`);
        }
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to delete playlist items", "error");
      }
    } catch (e) {
      console.error("Batch delete error:", e);
      setCompletedToast("Failed to delete playlist items", "error");
    }
  };

  const handleTrainProfileFromPlaylist = async (playlistIds) => {
    const ids = Array.isArray(playlistIds) ? playlistIds : [playlistIds];
    if (!ids.length) return;
    
    const countText = ids.length === 1 ? "favorite playlist" : `${ids.length} favorite playlists`;
    setProcessingStatus({ active: true, message: `Analyzing ${countText} & training AI taste profile...`, type: "info" });
    try {
      const res = await fetch(`${API_BASE}/playlists/train-profiles`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ playlist_ids: ids })
      });
      if (res.ok) {
        const data = await res.json();
        setUserProfile(data.profile);
        await fetchData();
        if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
        setCompletedToast(data.message || "AI taste profile successfully updated!");
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to train AI profile on playlist", "error");
      }
    } catch (e) {
      console.error("Train playlist error:", e);
      setCompletedToast("Error training AI profile from playlist", "error");
    }
  };

  const handleSaveProfile = async (newProfile) => {
    try {
      const res = await fetch(`${API_BASE}/profile`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(newProfile)
      });
      if (res.ok) {
        setUserProfile(await res.json());
        setCompletedToast("AI Memory Profile saved!");
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to save profile", "error");
      }
    } catch (e) {
      console.error("Save profile failed:", e);
      setCompletedToast("Failed to save profile", "error");
    }
  };

  const handleFeedbackSubmit = async (videoId, action, reason) => {
    setProcessingStatus({ active: true, message: "Training AI memory with your thoughts...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/profile/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_id: videoId, action, reason })
      });
      if (res.ok) {
        const data = await res.json();
        setUserProfile(data.profile);
        await fetchData();
        if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
        setCompletedToast("AI memory updated with your guidance!");
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Feedback failed", "error");
      }
    } catch (e) {
      console.error("Feedback failed:", e);
      setCompletedToast("Feedback failed", "error");
    }
  };

  const handleMarkWatched = async (videoId) => {
    try {
      const res = await fetch(`${API_BASE}/videos/${videoId}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: 'watched' })
      });
      if (res.ok) {
        fetchData();
        if (selectedPlaylistId) fetchPlaylistDetail(selectedPlaylistId);
      }
    } catch (e) {
      console.error("Mark watched failed:", e);
    }
  };

  const handleSaveYouTubeCredentials = async ({ api_key, access_token, refresh_token, client_id, client_secret, channel_handle }) => {
    try {
      const res = await fetch(`${API_BASE}/profile/youtube-credentials`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_key,
          access_token,
          refresh_token,
          client_id,
          client_secret,
          channel_handle
        })
      });
      if (res.ok) {
        const data = await res.json();
        await fetchData();
        if (data.refresh_error) {
          setCompletedToast(`Credentials saved, but token refresh failed: ${data.refresh_error}`, "error");
        } else {
          setCompletedToast(data.message || "YouTube credentials saved!");
        }
        return data;
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to save credentials", "error");
      }
    } catch (e) {
      console.error("Save YouTube credentials failed:", e);
      setCompletedToast("Failed to save credentials", "error");
    }
    return null;
  };

  const handleReanalyzeWithTranscript = async (videoId, transcriptText) => {
    setProcessingStatus({ active: true, message: "Re-analyzing AI with selected caption track...", type: "info" });
    try {
      const res = await fetch(`${API_BASE}/videos/${videoId}/reanalyze-transcript`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ transcript: transcriptText })
      });
      if (res.ok) {
        const data = await res.json();
        await fetchData();
        if (selectedPlaylistId) await fetchPlaylistDetail(selectedPlaylistId);
        setSelectedTakeawaysVideo(data.video);
        setCompletedToast("AI re-analyzed with selected caption track!");
      } else {
        const err = await res.json().catch(() => ({}));
        setCompletedToast(err.detail || "Failed to re-analyze video", "error");
      }
    } catch (e) {
      console.error("Re-analyze transcript failed:", e);
      setCompletedToast("Failed to re-analyze video", "error");
    }
  };

  return (
    <div style={{ minHeight: '100vh', display: 'flex', flexDirection: 'column' }}>
      
      {/* Header Navigation */}
      <Navbar
        activeTab={activeTab}
        setActiveTab={(tab) => {
          setActiveTab(tab);
          if (tab !== 'playlists') setSelectedPlaylistId(null);
        }}
        systemStatus={systemStatus}
        onOpenIngest={() => setIsIngestOpen(true)}
        onOpenApiKeyModal={() => setIsApiKeyOpen(true)}
      />

      {/* Main Content Area */}
      <main style={{ flex: 1, maxWidth: '1400px', width: '100%', margin: '0 auto', padding: '0 24px 48px' }}>
        
        {/* Playlists Hub or Playlist Dedicated Detail Page */}
        {activeTab === 'playlists' && (
          selectedPlaylistId && playlistDetail?.playlist?.id === selectedPlaylistId ? (
            <PlaylistDetailPage
              playlist={playlistDetail.playlist}
              videos={playlistDetail.videos}
              onBack={() => setSelectedPlaylistId(null)}
              onSelectTakeaways={(v) => setSelectedTakeawaysVideo(v)}
              onOpenFeedback={(v, mode = 'thought') => setFeedbackConfig({ video: v, mode })}
              onRetryVideo={handleRetryVideo}
              onRetryAllPlaceholders={handleRetryAllPlaceholders}
              onBatchDelete={handleBatchDeletePlaylistItems}
              onBatchMetadata={handleBatchMetadata}
              onBatchProcess={handleBatchProcessVideos}
              onProcessPlaylist={handleProcessPlaylist}
              onTrainPlaylist={handleTrainProfileFromPlaylist}
            />
          ) : (
            <PlaylistsView
              playlists={playlists}
              onFetchPlaylist={handleFetchPlaylist}
              onSelectPlaylist={(id) => setSelectedPlaylistId(id)}
              onProcessPlaylist={handleProcessPlaylist}
              onTrainPlaylist={handleTrainProfileFromPlaylist}
            />
          )
        )}

        {/* All Backlog Videos View */}
        {activeTab === 'triage' && (
          <TriageTable
            videos={videos}
            onSelectTakeaways={(v) => setSelectedTakeawaysVideo(v)}
            onOpenFeedback={(v, mode = 'thought') => setFeedbackConfig({ video: v, mode })}
            onRetryVideo={handleRetryVideo}
            onRetryAllPlaceholders={handleRetryAllPlaceholders}
          />
        )}

        {/* Subscriptions Tracker View */}
        {activeTab === 'subscriptions' && (
          <SubscriptionsView
            channels={channels}
            feedVideos={feedVideos}
            checkpoint={subscriptionCheckpoint}
            showSeen={showSeenSubscriptions}
            onSyncAllFeeds={handleSyncAllFeeds}
            onProcessFeed={handleProcessSubscriptionFeed}
            onSetCheckpoint={handleSetSubscriptionCheckpoint}
            onClearCheckpoint={handleClearSubscriptionCheckpoint}
            onToggleShowSeen={handleToggleShowSeenSubscriptions}
            onSelectTakeaways={(v) => setSelectedTakeawaysVideo(v)}
          />
        )}

        {/* AI Memory Profile View */}
        {activeTab === 'memory' && (
          <MemoryTuner
            profile={userProfile}
            playlists={playlists}
            onSaveProfile={handleSaveProfile}
            onTrainFromPlaylist={handleTrainProfileFromPlaylist}
          />
        )}
      </main>

      {/* Modals & Drawers */}
      <IngestModal
        isOpen={isIngestOpen}
        onClose={() => setIsIngestOpen(false)}
        onIngestSuccess={fetchData}
      />

      <TakeawayDrawer
        video={selectedTakeawaysVideo}
        onClose={() => setSelectedTakeawaysVideo(null)}
        onMarkWatched={handleMarkWatched}
        onReanalyzeWithTranscript={handleReanalyzeWithTranscript}
      />

      <FeedbackModal
        video={feedbackConfig.video}
        mode={feedbackConfig.mode}
        isOpen={Boolean(feedbackConfig.video)}
        onClose={() => setFeedbackConfig({ video: null, mode: 'thought' })}
        onSubmitFeedback={handleFeedbackSubmit}
      />

      <ApiKeyModal
        isOpen={isApiKeyOpen}
        onClose={() => setIsApiKeyOpen(false)}
        onSaveCredentials={handleSaveYouTubeCredentials}
        onAutoSyncAccount={handleAutoSyncAccount}
        systemStatus={systemStatus}
      />

      {/* Floating Processing & Status Progress Toast */}
      <ProcessingToast
        status={processingStatus}
        onClose={() => setProcessingStatus(null)}
      />

    </div>
  );
}
