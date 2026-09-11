import type { TestLabSession } from "@teachonce/shared";

export const testLabSession: TestLabSession = {
  workflowName: "Add a new team member",
  environmentLabel: "Sandbox",
  connected: true,
  checkedCount: 1,
  sandboxUrl: "sandbox.teachonce.local/people",
  sampleData: {
    name: "Anna Demo",
    email: "anna.demo@example.com",
    role: "Editor",
    workspace: "Acme Europe",
  },
  roleOptions: ["Viewer", "Member", "Editor", "Admin"],
  workspaceOptions: ["Acme Corp", "Acme Europe", "Acme APAC"],
  steps: [
    { id: "t1", index: 1, title: "Open member list", kind: "Browser action", state: "passed" },
    { id: "t2", index: 2, title: "Open invite form", kind: "Click action", state: "current" },
    { id: "t3", index: 3, title: "Enter member details", kind: "Form input", state: "upcoming" },
    { id: "t4", index: 4, title: "Send invitation", kind: "Submit action", state: "upcoming" },
  ],
  activity: [
    { id: "a1", time: "14:02:01", title: "Sandbox ready", detail: "Isolated environment initialized", level: "info" },
    { id: "a2", time: "14:02:02", title: "Step 1 passed", detail: "Opened member list successfully", level: "success" },
    { id: "a3", time: "14:02:03", title: "Step 2 waiting for sample data", detail: "Opening invite form…", level: "progress" },
  ],
  consoleLines: [
    "[sandbox] session teachonce.local booted in 412ms",
    "[step:1] navigate → /people  ✓ 200",
    "[step:2] click \"Add member\"  … awaiting sample data",
  ],
};

export interface SandboxPerson {
  initials: string;
  name: string;
  role: string;
  status: "Active" | "Sandbox";
  testUser?: boolean;
}

export const sandboxPeople: SandboxPerson[] = [
  { initials: "SC", name: "Sarah Chen", role: "Admin", status: "Active" },
  { initials: "MR", name: "Mike Ross", role: "Editor", status: "Active" },
  { initials: "AD", name: "Anna Demo", role: "Test user", status: "Sandbox", testUser: true },
];
