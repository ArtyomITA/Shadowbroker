/**
 * Port di upstream 7598af7: show_article -> open_article.
 * Il dossier si apre solo per una notizia GIA' caricata nel cruscotto; un
 * indirizzo scelto dall'agente non viene mai seguito.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

import { mergeData } from '@/hooks/useDataStore';
import { useAgentActions } from '@/hooks/useAgentActions';
import { articleSourceUrl, findNewsArticle } from '@/lib/newsArticles';

const NEWS = [
  { title: 'Port traffic update', summary: 'Container arrivals', link: 'https://news.example/port', coords: [1, 2] },
  { title: 'Local report without coordinates', link: 'https://news.example/local' },
  { title: 'Storm warning', link: 'https://news.example/storm', alertKey: 'storm-id', coords: [3, 4] },
];

describe('findNewsArticle', () => {
  beforeEach(() => mergeData({ news: NEWS }));

  it('trova per titolo, per parole del titolo e per link esatto', () => {
    expect(findNewsArticle({ query: 'port traffic update' })?.title).toBe('Port traffic update');
    expect(findNewsArticle({ query: 'container port' })?.title).toBe('Port traffic update');
    expect(findNewsArticle({ url: 'https://news.example/local' })?.title).toBe('Local report without coordinates');
  });

  it('usa alertKey come id e apre anche le storie senza coordinate', () => {
    expect(findNewsArticle({ query: 'storm' })?.id).toBe('storm-id');
    expect(findNewsArticle({ query: 'without coordinates' })?.id).toBe('Local report without coordinates|undefined,undefined');
    expect(findNewsArticle({ id: 'storm-id' })?.title).toBe('Storm warning');
  });

  it('non apre un altro articolo quando manca o l URL non e nel feed', () => {
    expect(findNewsArticle({ query: 'missing story' })).toBeNull();
    expect(findNewsArticle({ url: 'https://evil.example/' })).toBeNull();
    expect(findNewsArticle({})).toBeNull();
  });
});

describe('articleSourceUrl', () => {
  it.each(['javascript:alert(1)', 'data:text/html,hello', '//other.example/', 'https://user:password@example.com/', 'https://example.com/\bad'])(
    'rifiuta il link non sicuro %s',
    (url) => expect(articleSourceUrl(url)).toBeNull(),
  );
  it('accetta un link http(s) assoluto', () => {
    expect(articleSourceUrl('https://news.example/story')).toBe('https://news.example/story');
  });
});

describe('useAgentActions open_article', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('passa il riferimento al callback e non fa nulla senza articolo', async () => {
    let calls = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        calls += 1;
        if (calls > 1) await new Promise(() => {});
        return {
          ok: true,
          json: async () => ({
            actions: [
              { action: 'open_article', article: { query: 'Storm warning', url: 'https://news.example/storm' }, seq: 1 },
              { action: 'open_article', seq: 2 },
            ],
            cursor: 2,
          }),
        };
      }),
    );
    const onOpenArticle = vi.fn();
    renderHook(() => useAgentActions(vi.fn(), vi.fn(), true, undefined, undefined, onOpenArticle));
    await waitFor(() => expect(onOpenArticle).toHaveBeenCalledTimes(1));
    expect(onOpenArticle).toHaveBeenCalledWith({ query: 'Storm warning', url: 'https://news.example/storm' });
  });
});
