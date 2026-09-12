import type { Workflow } from "@teachonce/shared";

/*
 * Mock workflow library. Stands in for the backend until the API exists.
 * `spec` follows the versioned WorkflowSpecification contract in CONTRIBUTING.md.
 */

export const workflows: Workflow[] = [
  {
    id: "add-team-member",
    name: "Add a new team member",
    description: "Open the member list, enter details, and send an invitation.",
    icon: "user-plus",
    status: "running",
    triggerLabel: "Daily · 09:00",
    lastRunLabel: "Today, 09:00",
    successRate: 98,
    currentStepIndex: 1,
    currentStepDetail: "Opening invite form",
    /* Only read when the workflow is failing; Run Failed 156:1620 is the frame
       that shows it. */
    failure: {
      title: "Invite form wasn't found",
      description:
        "The page changed after this workflow was taught. Retry, or test with sample data to repair the step.",
    },
    spec: {
      version: "1.0",
      name: "Add a new team member",
      goal: "Invite a new member whenever HR adds a row to the onboarding sheet",
      trigger: { type: "schedule", label: "Daily · 09:00" },
      steps: [
        { type: "open_source", source: "people_admin" },
        { type: "open_form", source: "people_admin" },
        { type: "fill_fields", field: "name,role" },
        { type: "send_invitation", requiresApproval: true },
      ],
    },
    steps: [
      { id: "s1", index: 1, title: "Open member list", caption: "People page", state: "done" },
      { id: "s2", index: 2, title: "Open invite form", caption: "Add member", state: "current" },
      { id: "s3", index: 3, title: "Enter details", caption: "Name and role", state: "upcoming" },
      { id: "s4", index: 4, title: "Send invitation", caption: "Email invite", state: "upcoming" },
    ],
    runs: [
      {
        id: "r1",
        startedAt: "Today, 09:00",
        outcome: "success",
        summary: "Completed successfully",
        duration: "2m 14s",
        hasEvidence: true,
      },
      {
        id: "r2",
        startedAt: "Yesterday, 09:00",
        outcome: "success",
        summary: "Completed successfully",
        duration: "2m 02s",
        hasEvidence: true,
      },
    ],
  },
  {
    id: "daily-excel-report",
    name: "Update the daily Excel report",
    description: "Download new data, update the workbook, and email the report.",
    icon: "table",
    status: "stopped",
    triggerLabel: "Daily · 17:30",
    lastRunLabel: "30 Aug, 17:30",
    successRate: 94,
    currentStepIndex: 0,
    currentStepDetail: "Waiting for the daily report email",
    spec: {
      version: "1.0",
      name: "Process daily sales report",
      goal: "Update the team report when a valid email attachment arrives",
      trigger: { type: "email_received" },
      steps: [
        { type: "read_attachment", source: "outlook" },
        { type: "remove_duplicates", field: "order_id" },
        { type: "update_spreadsheet", requiresApproval: true },
        { type: "send_notification" },
      ],
    },
    steps: [
      { id: "s1", index: 1, title: "Receive report email", caption: "Outlook inbox", state: "upcoming" },
      { id: "s2", index: 2, title: "Extract attachment", caption: "Excel workbook", state: "upcoming" },
      { id: "s3", index: 3, title: "Remove duplicates", caption: "By order_id", state: "upcoming" },
      { id: "s4", index: 4, title: "Update team sheet", caption: "Needs approval", state: "upcoming" },
      { id: "s5", index: 5, title: "Notify manager", caption: "Summary message", state: "upcoming" },
    ],
    runs: [
      {
        id: "r1",
        startedAt: "30 Aug, 17:30",
        outcome: "success",
        summary: "Completed successfully",
        duration: "3m 41s",
        hasEvidence: true,
      },
      {
        id: "r2",
        startedAt: "29 Aug, 17:30",
        outcome: "failed",
        summary: "Attachment sender not on the allowlist",
        duration: "0m 12s",
      },
    ],
  },
];

export function getWorkflow(id: string): Workflow | undefined {
  return workflows.find((w) => w.id === id);
}
