# FraudLens Technical Requirements and Architecture

Purpose: the technical requirements and architecture for FraudLens itself, the system the fictional client Northwind would run.

> Status: placeholder. Fill in each section and remove the TODOs as you go.

## Scope

TODO: What this doc covers, and how it relates to the business requirements doc.

## Architecture overview

TODO: High-level diagram and a short walkthrough of how the pieces fit together. Link the BPMN diagrams in [bpmn/](bpmn/) where they help.

## Components

### Risk scoring model

TODO: Model choice, features, training approach, and where it's hosted.

### Data and query layer

TODO: Where transaction data lives, the schema, and how it's queried.

### AI assistant

TODO: What the assistant does, which model it uses, and how it's invoked.

### MCP tools

TODO: List of tools, what each one does, inputs and outputs.

### CLI

TODO: Commands and what they do.

## Data flow

TODO: How a transaction moves from intake to score to analyst review.

## Non-functional requirements

TODO: Latency, throughput, availability, and cost targets.

## Security and compliance

TODO: IAM approach, secrets handling, data protection, logging, and guardrails.

## Monitoring and logging

TODO: What gets logged, where, and what gets alerted on.

## Testing strategy

TODO: Unit, integration, and offline test approach. See CLAUDE.md for the offline test rules.

## Open questions

TODO: Decisions still to make.
