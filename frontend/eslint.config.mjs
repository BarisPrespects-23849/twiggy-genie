import next from "eslint-config-next/core-web-vitals";
import ts from "eslint-config-next/typescript";

const config = [
  ...next,
  ...ts,
  { ignores: [".next/**", ".next-prototype/**", "next-env.d.ts", "test-results/**", "playwright-report/**"] },
  {
    // Sample data may be used by the prototype and by tests, never by a production path.
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/app/prototype/**", "src/fixtures/**", "src/**/*.test.ts"],
    rules: {
      "no-restricted-imports": [
        "error",
        { patterns: [{ group: ["@/fixtures/*", "**/fixtures/*"], message: "Fixtures are for /prototype only." }] },
      ],
    },
  },
];

export default config;
