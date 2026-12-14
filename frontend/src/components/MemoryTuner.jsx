import React, { useState, useEffect } from 'react';
import {
  Brain, Plus, Trash2, CheckCircle2, ShieldAlert, Sparkles, Save,
  ListVideo, Loader2, BookOpen, Compass, Music
} from 'lucide-react';

function MemoryBucketCard({
  title,
  subtitle,
  icon,
  items,
  inputValue,
  onInputChange,
  onAdd,
  onRemove,
  placeholder,
  badgeBg,
  badgeBorder,
  badgeText,
}) {
  return (
    <div className="glass-panel" style={{ padding: '20px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
        {icon}
        <h3 style={{ fontSize: '1rem', fontWeight: 600 }}>{title}</h3>
      </div>
      <p style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginBottom: '12px' }}>
        {subtitle}
      </p>

      <div style={{ display: 'flex', gap: '8px', marginBottom: '14px' }}>
        <input
          type="text"
          value={inputValue}
          onChange={(e) => onInputChange(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && onAdd()}
          placeholder={placeholder}
          style={{
            flex: 1, padding: '8px 12px', borderRadius: '8px',
            border: '1px solid var(--border-color)', background: 'rgba(0,0,0,0.3)', color: '#fff',
            fontSize: '0.85rem'
          }}
        />
        <button className="btn-secondary" onClick={onAdd} style={{ padding: '8px 12px' }}>
          <Plus size={16} />
        </button>
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
        {items.length === 0 ? (
          <span style={{ fontSize: '0.8rem', color: 'var(--text-dim)', fontStyle: 'italic' }}>
            None added yet.
          </span>
        ) : (
          items.map((item, idx) => (
            <span
              key={idx}
              style={{
                display: 'inline-flex', alignItems: 'center', gap: '6px',
                background: badgeBg, border: `1px solid ${badgeBorder}`,
                color: badgeText, padding: '4px 10px', borderRadius: 'var(--radius-full)', fontSize: '0.8rem'
              }}
            >
              {item}
              <button
                onClick={() => onRemove(idx)}
                style={{ background: 'none', border: 'none', color: badgeText, cursor: 'pointer', padding: 0, display: 'flex' }}
                title="Remove"
              >
                <Trash2 size={12} />
              </button>
            </span>
          ))
        )}
      </div>
    </div>
  );
}

export default function MemoryTuner({ profile, playlists = [], onSaveProfile, onTrainFromPlaylist }) {
  const [masteredNoMore, setMasteredNoMore] = useState(profile?.mastered_no_more || profile?.known_topics || []);
  const [learningNeedMore, setLearningNeedMore] = useState(profile?.learning_need_more || profile?.interests || []);
  const [unknownNeeded, setUnknownNeeded] = useState(profile?.unknown_needed || []);
  const [unknownNotNeeded, setUnknownNotNeeded] = useState(profile?.unknown_not_needed || profile?.avoid_topics || []);
  const [entertainmentScenes, setEntertainmentScenes] = useState(profile?.entertainment_scenes || []);
  const [notes, setNotes] = useState(profile?.guidance_notes || '');

  const [selectedPlaylists, setSelectedPlaylists] = useState([]);
  const [training, setTraining] = useState(false);

  const [newMastered, setNewMastered] = useState('');
  const [newLearning, setNewLearning] = useState('');
  const [newUnknownNeeded, setNewUnknownNeeded] = useState('');
  const [newUnknownNotNeeded, setNewUnknownNotNeeded] = useState('');
  const [newEntertainment, setNewEntertainment] = useState('');
  const [saving, setSaving] = useState(false);
  const [savedSuccess, setSavedSuccess] = useState(false);

  useEffect(() => {
    if (profile) {
      setMasteredNoMore(profile.mastered_no_more || profile.known_topics || []);
      setLearningNeedMore(profile.learning_need_more || profile.interests || []);
      setUnknownNeeded(profile.unknown_needed || []);
      setUnknownNotNeeded(profile.unknown_not_needed || profile.avoid_topics || []);
      setEntertainmentScenes(profile.entertainment_scenes || []);
      setNotes(profile.guidance_notes || '');
    }
  }, [profile]);

  const handleAddTag = (list, setList, val, setVal) => {
    if (!val.trim()) return;
    if (!list.includes(val.trim())) {
      setList([...list, val.trim()]);
    }
    setVal('');
  };

  const handleRemoveTag = (list, setList, idx) => {
    setList(list.filter((_, i) => i !== idx));
  };

  const handleSave = async () => {
    setSaving(true);
    setSavedSuccess(false);
    await onSaveProfile({
      mastered_no_more: masteredNoMore,
      learning_need_more: learningNeedMore,
      unknown_needed: unknownNeeded,
      unknown_not_needed: unknownNotNeeded,
      entertainment_scenes: entertainmentScenes,
      guidance_notes: notes
    });
    setSaving(false);
    setSavedSuccess(true);
    setTimeout(() => setSavedSuccess(false), 2000);
  };

  const togglePlaylistSelection = (id) => {
    setSelectedPlaylists(prev =>
      prev.includes(id) ? prev.filter(pId => pId !== id) : [...prev, id]
    );
  };

  const handleSelectAllPlaylists = () => {
    if (selectedPlaylists.length === playlists.length) {
      setSelectedPlaylists([]);
    } else {
      setSelectedPlaylists(playlists.map(p => p.id));
    }
  };

  const handleTrainFromSelectedPlaylists = async () => {
    if (!selectedPlaylists.length || !onTrainFromPlaylist) return;
    setTraining(true);
    await onTrainFromPlaylist(selectedPlaylists);
    setTraining(false);
  };

  const selectedVideosCount = playlists
    .filter(p => selectedPlaylists.includes(p.id))
    .reduce((acc, p) => acc + (p.item_count || 0), 0);

  return (
    <div style={{ maxWidth: '1150px', margin: '0 auto' }}>

      {/* Header */}
      <div className="glass-panel" style={{ padding: '24px', marginBottom: '24px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <Brain size={28} color="#a855f7" />
          <div>
            <h2 style={{ fontSize: '1.25rem', fontWeight: 700 }}>AI Knowledge &amp; Need Memory</h2>
            <p style={{ fontSize: '0.85rem', color: 'var(--text-muted)', marginTop: '2px' }}>
              Tracks what you already know (don&apos;t need more of), what you&apos;re learning, what&apos;s unknown &amp; needed, and your entertainment scenes.
            </p>
          </div>
        </div>

        <button className="btn-primary" onClick={handleSave} disabled={saving}>
          {savedSuccess ? (
            <><CheckCircle2 size={16} /> Saved!</>
          ) : saving ? (
            'Saving...'
          ) : (
            <><Save size={16} /> Save AI Memory</>
          )}
        </button>
      </div>

      {/* Train AI from Multiple Favorite Playlists */}
      <div className="glass-panel" style={{ padding: '24px', marginBottom: '24px', borderColor: 'rgba(168, 85, 247, 0.3)', background: 'linear-gradient(135deg, rgba(88, 28, 135, 0.15) 0%, rgba(30, 27, 75, 0.25) 100%)' }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px', marginBottom: '12px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <ListVideo size={22} color="#c084fc" />
            <div>
              <h3 style={{ fontSize: '1.05rem', fontWeight: 600 }}>Train AI Memory from Playlists</h3>
              <p style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>
                Select favorite playlists (e.g. Good stuff, Learning) to populate what you&apos;re learning and the entertainment scenes you enjoy.
              </p>
            </div>
          </div>

          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            {playlists.length > 0 && (
              <button className="btn-secondary" onClick={handleSelectAllPlaylists} style={{ fontSize: '0.78rem', padding: '6px 12px' }}>
                {selectedPlaylists.length === playlists.length ? 'Deselect All' : 'Select All'}
              </button>
            )}
            <button
              className="btn-primary"
              onClick={handleTrainFromSelectedPlaylists}
              disabled={training || selectedPlaylists.length === 0}
              style={{ background: 'linear-gradient(135deg, #9333ea 0%, #6366f1 100%)', opacity: selectedPlaylists.length === 0 ? 0.6 : 1 }}
            >
              {training ? (
                <><Loader2 size={16} className="spin" style={{ animation: 'spin 1s linear infinite' }} /> Training AI...</>
              ) : (
                <><Brain size={16} /> Train on {selectedPlaylists.length} Playlist(s) ({selectedVideosCount} videos)</>
              )}
            </button>
          </div>
        </div>

        {playlists.length === 0 ? (
          <p style={{ fontSize: '0.82rem', color: 'var(--text-dim)', fontStyle: 'italic' }}>
            No playlists synced yet. Auto-Sync your YouTube account or fetch a playlist URL first.
          </p>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', gap: '10px', maxHeight: '220px', overflowY: 'auto', paddingRight: '4px' }}>
            {playlists.map((pl) => {
              const isSelected = selectedPlaylists.includes(pl.id);
              return (
                <div
                  key={pl.id}
                  onClick={() => togglePlaylistSelection(pl.id)}
                  style={{
                    display: 'flex', alignItems: 'center', gap: '10px', padding: '10px 12px', borderRadius: '8px', cursor: 'pointer',
                    border: isSelected ? '1px solid #a855f7' : '1px solid var(--border-color)',
                    background: isSelected ? 'rgba(168, 85, 247, 0.15)' : 'rgba(0,0,0,0.25)',
                    transition: 'all 0.15s ease'
                  }}
                >
                  <input type="checkbox" checked={isSelected} onChange={() => {}} style={{ accentColor: '#a855f7', cursor: 'pointer' }} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: '0.85rem', fontWeight: 600, color: '#fff', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {pl.title}
                    </div>
                    <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>
                      {pl.item_count} videos &bull; {pl.processed_count} analyzed
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 5 Memory Buckets */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(330px, 1fr))', gap: '20px' }}>
        <MemoryBucketCard
          title="Currently Learning (Need More)"
          subtitle="Topics you are actively studying and want deeper resources on."
          icon={<BookOpen size={18} color="#818cf8" />}
          items={learningNeedMore}
          inputValue={newLearning}
          onInputChange={setNewLearning}
          onAdd={() => handleAddTag(learningNeedMore, setLearningNeedMore, newLearning, setNewLearning)}
          onRemove={(idx) => handleRemoveTag(learningNeedMore, setLearningNeedMore, idx)}
          placeholder="e.g. Distributed Systems, Rust async"
          badgeBg="rgba(99, 102, 241, 0.15)"
          badgeBorder="rgba(99, 102, 241, 0.3)"
          badgeText="#a5b4fc"
        />

        <MemoryBucketCard
          title="Mastered / Don't Need More"
          subtitle="Topics you already know well enough and want to skip."
          icon={<CheckCircle2 size={18} color="#34d399" />}
          items={masteredNoMore}
          inputValue={newMastered}
          onInputChange={setNewMastered}
          onAdd={() => handleAddTag(masteredNoMore, setMasteredNoMore, newMastered, setNewMastered)}
          onRemove={(idx) => handleRemoveTag(masteredNoMore, setMasteredNoMore, idx)}
          placeholder="e.g. Basic React hooks, Git basics"
          badgeBg="rgba(16, 185, 129, 0.15)"
          badgeBorder="rgba(16, 185, 129, 0.3)"
          badgeText="#34d399"
        />

        <MemoryBucketCard
          title="Unknown &amp; Needed"
          subtitle="Things you don't know yet that ARE needed or valuable for you."
          icon={<Compass size={18} color="#fbbf24" />}
          items={unknownNeeded}
          inputValue={newUnknownNeeded}
          onInputChange={setNewUnknownNeeded}
          onAdd={() => handleAddTag(unknownNeeded, setUnknownNeeded, newUnknownNeeded, setNewUnknownNeeded)}
          onRemove={(idx) => handleRemoveTag(unknownNeeded, setUnknownNeeded, idx)}
          placeholder="e.g. Kubernetes networking, Linear algebra"
          badgeBg="rgba(245, 158, 11, 0.15)"
          badgeBorder="rgba(245, 158, 11, 0.3)"
          badgeText="#fcd34d"
        />

        <MemoryBucketCard
          title="Unknown &amp; Not Needed"
          subtitle="Topics you don't know and don't need (always skip/low)."
          icon={<ShieldAlert size={18} color="#f43f5e" />}
          items={unknownNotNeeded}
          inputValue={newUnknownNotNeeded}
          onInputChange={setNewUnknownNotNeeded}
          onAdd={() => handleAddTag(unknownNotNeeded, setUnknownNotNeeded, newUnknownNotNeeded, setNewUnknownNotNeeded)}
          onRemove={(idx) => handleRemoveTag(unknownNotNeeded, setUnknownNotNeeded, idx)}
          placeholder="e.g. Celebrity drama, Clickbait news"
          badgeBg="rgba(244, 63, 94, 0.15)"
          badgeBorder="rgba(244, 63, 94, 0.3)"
          badgeText="#fb7185"
        />

        <MemoryBucketCard
          title="Entertainment &amp; Scenes"
          subtitle="Music, live DJ sets, cinema, art, gaming vibes you want more of."
          icon={<Music size={18} color="#c084fc" />}
          items={entertainmentScenes}
          inputValue={newEntertainment}
          onInputChange={setNewEntertainment}
          onAdd={() => handleAddTag(entertainmentScenes, setEntertainmentScenes, newEntertainment, setNewEntertainment)}
          onRemove={(idx) => handleRemoveTag(entertainmentScenes, setEntertainmentScenes, idx)}
          placeholder="e.g. House & Techno live sets, Video essays"
          badgeBg="rgba(168, 85, 247, 0.15)"
          badgeBorder="rgba(168, 85, 247, 0.3)"
          badgeText="#e9d5ff"
        />
      </div>

      {/* System Guidance Notes */}
      <div className="glass-panel" style={{ padding: '20px', marginTop: '20px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px' }}>
          <Sparkles size={18} color="#f59e0b" />
          <h3 style={{ fontSize: '1rem', fontWeight: 600 }}>Custom System Instructions</h3>
        </div>
        <textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          rows={4}
          placeholder="Additional rules for Gemma 12B triage..."
          style={{
            width: '100%', padding: '12px', borderRadius: '8px',
            border: '1px solid var(--border-color)', background: 'rgba(0,0,0,0.3)', color: '#fff',
            fontSize: '0.85rem', resize: 'vertical', lineHeight: 1.5
          }}
        />
      </div>

    </div>
  );
}
