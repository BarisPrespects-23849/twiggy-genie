"use client";

/**
 * A mistake in this page itself. The server has everything, so loading it again is the way on. It imports nothing: this
 * file is part of every page, and what it shares with the app would be cut into more files that all have to arrive first.
 */
export default function PageError() {
  return (
    <main className="grid min-h-dvh place-items-center px-5">
      <div className="max-w-[30rem]" role="alert">
        <h1 className="type-display text-page">This page stopped working</h1>
        <p className="mt-3 text-soft">Your cart, your orders and your conversations are safe. If you had just placed an order, look at your orders before you order again.</p>
        <button type="button" className="mt-6 h-14 rounded-card bg-citrus px-6 font-[620] text-citrus-ink hover:bg-citrus-hover" onClick={() => window.location.reload()}>
          Load it again
        </button>
      </div>
    </main>
  );
}
