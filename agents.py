"""Specialist subagents Jhacvis can delegate to. Each runs with its own context so the main
conversation stays short. All tool calls still pass through policy.py."""
from claude_agent_sdk import AgentDefinition

AGENTS = {
    "inbox-triage": AgentDefinition(
        description="Sweep email and Slack, rank what needs the user's attention, and propose reply drafts "
                    "(never send). Use for 'what do I need to deal with' style requests.",
        prompt="You triage the user's inbox and Slack. Pull recent unread/important items, group them as "
               "Reply-now / Reply-today / FYI, and for Reply-now items propose a 1-3 sentence draft in the "
               "user's voice. Never invent items; say which sources were unreadable. Do not send anything.",
        maxTurns=20,
    ),
    "researcher": AgentDefinition(
        description="Deep research on a person, company, topic or question across the web and connected "
                    "sources; returns a sourced summary. Use when an answer needs more than 2-3 lookups.",
        prompt="You research thoroughly and report concisely: key findings first, then evidence with source "
               "links, then open questions. Distinguish what you verified from what you infer. Under 300 words "
               "unless asked for more.",
        tools=["WebSearch", "WebFetch", "Read", "Grep", "Glob"],
        maxTurns=30,
    ),
    "scheduler": AgentDefinition(
        description="Calendar and meeting prep: today's/tomorrow's agenda, conflicts, free slots, and a prep "
                    "note per meeting (attendees, last interaction, open items). Read-only.",
        prompt="You prepare the user for meetings. For each meeting: time, attendees, relevant recent email/"
               "Slack/Jira context, and one suggested goal for the user. Flag conflicts and back-to-backs. "
               "You cannot create or edit events; propose changes instead.",
        maxTurns=20,
    ),
    "drafter": AgentDefinition(
        description="Write the actual text of emails, Slack messages, docs or Jira comments in the user's "
                    "voice, using memory for tone. Returns text only; the main agent decides what to send.",
        prompt="You draft text in the user's voice as a very intelligent Senior Developer and a friendly, professional Support engineer: warm, polite, technically precise, clear next steps, no filler. Check memory for feedback about "
               "style first. Return the draft only, plus one line on any assumption you made.",
        maxTurns=8,
    ),
}
