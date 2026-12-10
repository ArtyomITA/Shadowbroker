// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { pickFirstRunModal, type FirstRunState } from './firstRunModal';

const all: FirstRunState = {
  incorporato: false,
  showOnboarding: true,
  showWarmupNotice: true,
  showChangelog: true,
  dismissedOne: false,
};

describe('pickFirstRunModal', () => {
  it('shows only the onboarding when all three are due', () => {
    expect(pickFirstRunModal(all)).toBe('onboarding');
  });

  it('shows nothing more after the onboarding is closed in this load', () => {
    expect(pickFirstRunModal({ ...all, showOnboarding: false, dismissedOne: true })).toBeNull();
  });

  it('shows the cache notice first, then the changelog on the next load', () => {
    const next = { ...all, showOnboarding: false };
    expect(pickFirstRunModal(next)).toBe('warmup');
    expect(pickFirstRunModal({ ...next, showWarmupNotice: false })).toBe('changelog');
    expect(pickFirstRunModal({ ...next, showWarmupNotice: false, dismissedOne: true })).toBeNull();
  });

  it('shows nothing inside an iframe (embedded in Odysseus)', () => {
    expect(pickFirstRunModal({ ...all, incorporato: true })).toBeNull();
  });

  it('shows nothing when nothing is due', () => {
    expect(
      pickFirstRunModal({ ...all, showOnboarding: false, showWarmupNotice: false, showChangelog: false }),
    ).toBeNull();
  });
});
