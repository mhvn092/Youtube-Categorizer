import { test, expect } from '@playwright/test';

test.describe('YouTube Video Categorizer E2E', () => {
  test('boots cleanly with zero console or page errors', async ({ page }) => {
    const errors = [];
    page.on('pageerror', (err) => errors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });

    await page.goto('/');
    await expect(page.getByText('Good stuff (Private)')).toBeVisible();
    expect(errors).toEqual([]);
  });

  test('trained playlist Good stuff (Private) has no mid/low/skip videos', async ({ page }) => {
    await page.goto('/');
    await page.getByText('Good stuff (Private)').click();
    await expect(page.getByRole('heading', { name: 'Good stuff (Private)' })).toBeVisible();

    // Ensure no mid, low, or skip priority badges remain on the page
    await expect(page.locator('.badge-priority.priority-mid')).toHaveCount(0);
    await expect(page.locator('.badge-priority.priority-low')).toHaveCount(0);
    await expect(page.locator('.badge-priority.priority-skip')).toHaveCount(0);
  });

  test('triage backlog renders and opens takeaways drawer', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: /All Backlog Videos/i }).click();
    const takeawaysBtn = page.getByRole('button', { name: /Takeaways/i }).first();
    await expect(takeawaysBtn).toBeVisible();
    await takeawaysBtn.click();
    await expect(page.getByText(/Main Takeaways/i)).toBeVisible();
  });

  test('subscriptions chronological feed, persistent checkpoint, and clear', async ({ page, request }) => {
    await request.delete('http://127.0.0.1:8000/api/subscriptions/checkpoint');
    await page.goto('/');
    await page.getByRole('button', { name: /Subscriptions/i }).click();
    await expect(page.getByText('Subscriptions Feed (Chronological)')).toBeVisible();

    const rows = page.locator('table').first().locator('tbody tr');
    await expect(async () => {
      expect(await rows.count()).toBeGreaterThan(2);
    }).toPass();
    const initialCount = await rows.count();

    // Set checkpoint on the 3rd row
    await page.getByRole('button', { name: /Seen Up Here/i }).nth(2).click();
    await expect(page.getByText(/Checkpoint active:/i)).toBeVisible();
    await expect(rows).toHaveCount(2);

    // Reload and verify checkpoint persists
    await page.reload();
    await page.getByRole('button', { name: /Subscriptions/i }).click();
    await expect(page.getByText(/Checkpoint active:/i)).toBeVisible();
    await expect(rows).toHaveCount(2);

    // Toggle Show Older / Seen
    await page.getByRole('button', { name: /Show Older \/ Seen/i }).click();
    await expect(rows).toHaveCount(initialCount);

    // Clear checkpoint
    await page.getByRole('button', { name: /Clear Checkpoint/i }).click();
    await expect(page.getByText(/No checkpoint set/i)).toBeVisible();
    await expect(rows).toHaveCount(initialCount);
  });

  test('AI Memory Profile and Cookie/API modal render cleanly', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: /AI Memory/i }).click();
    await expect(page.getByText(/Currently Learning \(Need More\)/i)).toBeVisible();
    await expect(page.getByText(/Mastered \/ Don't Need More/i)).toBeVisible();
    await expect(page.getByText(/Entertainment & Scenes/i)).toBeVisible();

    // Open API / Cookies modal from header
    await page.locator('header button').filter({ hasText: /Cookies|API|OAuth/i }).first().click();
    await expect(page.getByText(/cookies\.txt|Cookie Health|YouTube API/i).first()).toBeVisible();
  });
});
