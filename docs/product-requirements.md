# Product Requirements

## Product statement

TeachOnce enables non-technical employees to create business automations by demonstrating a task once. The application translates recorded activity into an understandable process and generates the technical n8n workflow behind it.

## Target users

### Business user

An employee who regularly uses email, spreadsheets, shared drives, CRM tools, or web applications but has no workflow automation or API experience.

### Technical administrator

An IT or automation specialist who manages connectors, credentials, permissions, reusable templates, and production workflow policies.

## Primary user journey

### 1. Start recording

The user names the task and starts a recording session. TeachOnce captures supported browser actions as structured events rather than relying only on video.

### 2. Understand the process

The system groups individual actions into business phases such as "Find the report", "Validate the data", and "Notify the manager".

### 3. Detect the goal

The AI summarizes the intended result and asks for information that could not be observed, including schedule, exceptions, approval rules, and expected output.

### 4. Configure connections safely

The user connects required services through the credential manager. The AI may request a capability such as "Read email attachments" but must never receive the underlying secret.

### 5. Generate the workflow

A specialized agent maps the approved business phases to supported n8n nodes, connections, conditions, and data mappings.

### 6. Review and edit

The user can edit the human-readable workflow directly or ask the editor agent to make a change in natural language.

### 7. Test safely

TeachOnce executes a dry run using sample or isolated data. It shows all intended side effects before any production change occurs.

### 8. Activate and manage

The user activates the workflow, selects a schedule or trigger, shares it with permitted team members, and monitors future executions.

## Functional requirements

### FR-01 Workflow recording

- Capture clicks, navigation, selected controls, file operations, and user-provided explanations for supported applications.
- Allow pause, resume, deletion, and manual correction of captured steps.
- Redact password fields, tokens, and configured sensitive regions.

### FR-02 Phase generation

- Group low-level actions into understandable business phases.
- Mark the happy path separately from exceptions.
- Allow users to rename, reorder, add, or remove phases.

### FR-03 Goal detection

- Generate a plain-language goal statement.
- Ask only for missing information that changes workflow behavior.
- Require confirmation before workflow generation.

### FR-04 Credential manager

- Store credentials encrypted and separately from prompts and recordings.
- Expose capability-scoped connection references to workflow generation.
- Allow administrators to revoke a connection without editing every workflow manually.

### FR-05 Workflow generation agent

- Generate valid n8n workflow JSON using an allowlist of supported nodes.
- Validate required fields and connections before importing into n8n.
- Explain unsupported recorded actions and request an alternative.

### FR-06 Visual editor

- Display business actions rather than technical node names by default.
- Show triggers, actions, decisions, approvals, and outputs.
- Provide an optional technical view for advanced users.

### FR-07 Editor agent

- Accept instructions such as "Run this every weekday" or "Ask me before sending the email".
- Present a change summary before applying modifications.
- Prevent changes that exceed the user's permissions.

### FR-08 Safe test run

- Run with sample, mocked, or isolated data where possible.
- Display planned reads, writes, outgoing messages, and deletions.
- Prevent destructive actions by default.
- Require explicit approval before a real side effect.

### FR-09 Workflow management

- List draft, test, active, paused, and failed workflows.
- Support timer triggers and event-based triggers.
- Allow authorized sharing and later editing.
- Display understandable execution results and recovery actions.

### FR-10 Templates

- Provide templates for email-to-spreadsheet, daily reporting, data-quality checks, market research, and customer-feedback processing.
- Allow a template to be customized through recording or chat.

### FR-11 Version snapshots

- Store workflow revisions and their change summaries.
- Support comparison and rollback.
- This requirement is optional for the first hackathon MVP.

## Non-functional requirements

- **Privacy:** minimize captured data and allow deletion before AI processing.
- **Security:** isolate credentials, enforce least privilege, and audit sensitive actions.
- **Explainability:** show what the system understood and why each workflow step exists.
- **Reliability:** validate generated workflows before import and provide retry/error handling.
- **Usability:** a first-time business user should complete the supported tutorial without learning n8n concepts.

## Out of scope for the first MVP

- Unrestricted desktop recording across every application.
- Automatic connector generation for unknown services.
- Fully autonomous workflow activation.
- Production-grade multi-tenant billing.
- Automatic optimization of entire company processes.

