# Sample data for the prototype and the tests

- `streams/*.json`: recorded from the **real backend** by `scripts/record-streams.sh`. The catalogue behind them is
  invented (`scripts/streams/catalogue.py`), the model is scripted, ids and times are made neutral. They contain no
  row of the competition dataset and no real person.
- `synthetic.ts`: written by hand, for what the recorder cannot produce. Kept small on purpose: handwritten events
  show what we expect, recorded ones show what happens.
- `screens.ts`: which stream each still at `/prototype/screens` shows, and where it stops.
- `demo/`: the sample backend of the interactive demo at `/prototype`. It invents events and answers in the browser, by the same
  rules as the real one: one restaurant per cart, no avoided allergen, each approval its own yes. `past.ts` plays the person's
  history through it, `clock.ts` lets time run faster while an order is watched.
- `kinds.ts`: the names of the catalogue's 46 kinds of dish, so that a test can check the photos.
- `person.ts`: an invented profile and history.

`npm run fixtures:check` validates every event, the demo's included, against the backend's own Pydantic models. Only
`src/app/prototype/**` and tests may import this folder (ESLint enforces it), and those routes are not compiled into
a production build (`scripts/check-bundle.sh` proves it).
