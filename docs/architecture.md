# Proposed Architecture

## Overview

```text
Recorder / Web UI
        |
        v
Event Normalizer ----> Redaction Layer
        |                    |
        +---------+----------+
                  v
          Process Understanding
          - phase generation
          - goal detection
          - clarification
                  |
                  v
       LangGraph Workflow Agent
          |              |
          v              v
   Connector Catalog   Policy Engine
          |              |
          +------+-------+
                 v
         n8n Workflow Generator
                 |
                 v
        Validator / Safe Test Runner
                 |
          Human approval gate
                 |
                 v
          Self-hosted n8n runtime
```

## Components

### Recorder

Captures supported browser interactions as structured events. Screen images should be optional context, not the primary record. Password and configured sensitive fields must never be captured.

### Event normalizer

Converts application-specific events into common actions such as `open_source`, `search_items`, `download_file`, `read_table`, `filter_rows`, `write_records`, and `send_notification`.

### Process understanding

Uses the LLM to group events into phases, infer the goal, identify missing conditions, and present an editable plain-language representation.

### Connector catalog

Defines approved capabilities and their mappings to n8n nodes. The AI selects a capability; it does not construct arbitrary credential-bearing requests.

### Policy engine

Enforces rules such as mandatory approval for deletion, external messaging, high-value transactions, or sensitive data transfer.

### LangGraph workflow agent

Maintains workflow-generation state and routes between clarification, connector selection, validation, revision, and approval steps.

### n8n adapter

Produces deterministic n8n workflow JSON from the agent's structured workflow specification and imports validated workflows through the n8n API.

### Safe test runner

Uses mocked connectors, sample data, read-only modes, or isolated test destinations. It produces a side-effect preview before activation.

### Credential manager

Stores encrypted credentials outside model context. Workflows refer to credential IDs and narrowly scoped capabilities.

## Suggested domain model

```text
User
Workspace
Connection
RecordingSession
RecordedEvent
BusinessPhase
WorkflowSpecification
WorkflowVersion
TestRun
Approval
Execution
AuditEvent
```

## First supported integration path

The hackathon should support one complete path:

```text
Email trigger
  -> attachment extraction
  -> spreadsheet parsing
  -> duplicate validation
  -> preview and approval
  -> spreadsheet update
  -> notification
```

This path demonstrates recording, AI interpretation, multiple connectors, workflow generation, safe testing, human approval, and understandable execution history.

