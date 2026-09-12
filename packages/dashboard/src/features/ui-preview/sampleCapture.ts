/*
 * The mock page Figma draws inside Evidence Inspector 131:379 (nodes 133:379 to
 * 133:391), rebuilt as an SVG so the preview has a real capture to censor
 * instead of a grey box. Preview only — the product passes a real screenshot.
 *
 * Every name, address and domain here is invented sample data on a .test
 * domain, which is reserved by RFC 2606 and can never resolve.
 */

const NAV = ["Overview", "People", "Projects", "Activity", "Settings"];

const ROWS = [
  ["Sarah Chen", "sarah.chen@orbit.demo", "Admin", "Active"],
  ["Mike Ross", "mike.ross@orbit.demo", "Editor", "Active"],
  ["Anna Demo", "anna.demo@orbit.demo", "Test user", "Sandbox"],
];

const COLS = [238, 344, 496, 560];

const svg = `
<svg xmlns="http://www.w3.org/2000/svg" width="1048" height="486" viewBox="0 0 1048 486" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif">
  <rect width="1048" height="486" rx="14" fill="#fbfcfd"/>
  <rect width="1048" height="52" fill="#e8ecf1"/>
  <rect x="128" y="12" width="760" height="28" rx="8" fill="#fafbfc"/>
  <text x="148" y="30" font-size="11" fill="#6b7585">sandbox.company.test/people</text>
  <rect y="52" width="178" height="434" fill="#f0f2f6"/>
  <text x="24" y="94" font-size="17" font-weight="600" fill="#1c2129">Orbit</text>
  ${NAV.map((n, i) => `<text x="24" y="${132 + i * 21}" font-size="12" font-weight="500" fill="#6b7585">${n}</text>`).join("")}
  <text x="214" y="104" font-size="22" font-weight="600" fill="#1f242b">Member directory</text>
  <text x="214" y="126" font-size="12" fill="#6e7885">Manage access, roles, and invitations for your team.</text>
  <rect x="214" y="154" width="800" height="280" rx="12" fill="#ffffff" stroke="#d6dbe3"/>
  <path d="M214 166a12 12 0 0 1 12-12h776a12 12 0 0 1 12 12v36H214z" fill="#f4f6f9"/>
  ${["Name", "Email", "Role", "Status"].map((h, i) => `<text x="${COLS[i]}" y="${183}" font-size="11" font-weight="500" fill="#6b7585">${h}</text>`).join("")}
  ${ROWS.map(
    (row, r) =>
      row
        .map(
          (cell, c) =>
            `<text x="${COLS[c]}" y="${233 + r * 23}" font-size="13" font-weight="500" fill="#333b45">${cell}</text>`,
        )
        .join(""),
  ).join("")}
</svg>`;

export const SAMPLE_CAPTURE = `data:image/svg+xml;utf8,${encodeURIComponent(svg.trim())}`;
