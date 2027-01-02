import { NextRequest, NextResponse } from 'next/server'
import { waitUntil } from '@vercel/functions'
import Groq from 'groq-sdk'
import { createAdminClient } from '@/lib/supabase/admin'

const MAX_HISTORY = 20

async function sendTg(chatId: number, text: string) {
  const token = process.env.TELEGRAM_BOT_TOKEN!
  const chunks: string[] = []
  for (let i = 0; i < text.length; i += 4000) chunks.push(text.slice(i, i + 4000))
  for (const chunk of chunks) {
    await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chat_id: chatId, text: chunk }),
    })
  }
}

async function processMessage(chatId: number, userText: string) {
  const db = createAdminClient()
  const groq = new Groq({ apiKey: process.env.GROQ_API_KEY })

  if (userText.trim() === '/clear') {
    await db.from('telegram_claude_history').delete().eq('chat_id', chatId)
    await sendTg(chatId, 'Conversation cleared.')
    return
  }

  // Load recent history (newest first → reverse for chronological order)
  const { data: rows } = await db
    .from('telegram_claude_history')
    .select('role, content')
    .eq('chat_id', chatId)
    .order('created_at', { ascending: false })
    .limit(MAX_HISTORY)

  const history = (rows ?? []).reverse()

  const messages: Groq.Chat.ChatCompletionMessageParam[] = [
    ...history.map(r => ({
      role: r.role as 'user' | 'assistant',
      content: r.content,
    })),
    { role: 'user', content: userText },
  ]

  let reply: string
  try {
    const response = await groq.chat.completions.create({
      model: 'openai/gpt-oss-120b',
      max_tokens: 2048,
      messages: [
        {
          role: 'system',
          content:
            'You are a job search assistant accessed via Telegram. ' +
            'The conversation history includes job alerts that were sent to the user — each alert lists job title, company, score, and URL. ' +
            'When the user asks about a job or company, refer to those alerts. ' +
            'You can help with: explaining job requirements, researching companies, writing cover letters, interview preparation, and career advice. ' +
            'Keep replies concise and clear. Use plain text — avoid markdown tables or heavy formatting.',
        },
        ...messages,
      ],
    })
    reply = response.choices[0]?.message?.content ?? '(empty response)'
  } catch (err) {
    reply = `Error: ${(err as Error).message}`
  }

  // Persist both turns
  await db.from('telegram_claude_history').insert([
    { chat_id: chatId, role: 'user',      content: userText },
    { chat_id: chatId, role: 'assistant', content: reply },
  ])

  // Trim old messages
  const { data: all } = await db
    .from('telegram_claude_history')
    .select('id')
    .eq('chat_id', chatId)
    .order('created_at', { ascending: false })
  if (all && all.length > MAX_HISTORY * 2) {
    const toDelete = all.slice(MAX_HISTORY * 2).map(r => r.id)
    await db.from('telegram_claude_history').delete().in('id', toDelete)
  }

  await sendTg(chatId, reply)
}

// ── Inline buttons on job cards ────────────────────────────────────────────────

const GH_REPO = 'mohamedkhalaf0045-stack/job-alert'
// job ids are LinkedIn numbers or short hashes; never pass anything else on
const JOB_ID_RE = /^[A-Za-z0-9_-]{1,56}$/

async function answerCallback(callbackId: string, text: string) {
  await fetch(`https://api.telegram.org/bot${process.env.TELEGRAM_BOT_TOKEN}/answerCallbackQuery`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ callback_query_id: callbackId, text, show_alert: false }),
  })
}

/** 📁 CV + Cover Letter: start the drive-pack workflow for this job. */
async function startDrivePack(chatId: number, callbackId: string, jobId: string,
                              mode: 'pack' | 'email' = 'pack') {
  if (!JOB_ID_RE.test(jobId)) {
    await answerCallback(callbackId, 'Invalid job id')
    return
  }
  if (!process.env.GH_PAT) {
    await answerCallback(callbackId, 'GH_PAT is not set on the server')
    await sendTg(chatId, '📁 Could not start the Drive folder: GH_PAT is not set in Vercel.')
    return
  }
  const res = await fetch(
    `https://api.github.com/repos/${GH_REPO}/actions/workflows/drive-pack.yml/dispatches`,
    {
      method: 'POST',
      headers: {
        Authorization:          `Bearer ${process.env.GH_PAT}`,
        Accept:                 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'Content-Type':         'application/json',
      },
      body: JSON.stringify({
        ref: 'main',
        inputs: mode === 'email' ? { job_id: jobId, mode: 'email' } : { job_id: jobId },
      }),
    },
  )
  if (res.status === 204) {
    await answerCallback(callbackId, mode === 'email'
      ? '✉️ Drafting the Gmail email… ready in 2-4 min'
      : '📁 Creating CV + cover letter… ready in 2-4 min')
  } else {
    await answerCallback(callbackId, 'Could not start the Drive folder')
    await sendTg(chatId, `📁 Could not start the Drive folder (GitHub HTTP ${res.status}).`)
  }
}

async function processCallback(cq: {
  id: string; data?: string; message?: { chat?: { id: number } }; from?: { id: number }
}) {
  const chatId = cq.message?.chat?.id ?? cq.from?.id
  const data = cq.data ?? ''
  if (!chatId) return
  // 📁 CV + Cover Letter. cover_/cv_ come from older cards and now create on
  // demand too (pre-generated drafts are off).
  // ✉️ Email (LinkedIn post cards): Gmail draft with the tailored CV attached.
  const m = /^(drive|cover|cv|email)_(.+)$/.exec(data)
  if (m) {
    await startDrivePack(chatId, cq.id, m[2], m[1] === 'email' ? 'email' : 'pack')
  } else {
    // Other buttons are handled by the Python worker when it polls; just stop
    // the loading spinner here.
    await answerCallback(cq.id, '')
  }
}

export async function POST(req: NextRequest) {
  // Telegram sends the secret_token given to setWebhook in this header. When
  // TELEGRAM_WEBHOOK_SECRET is set, anything without it is not from Telegram.
  const secret = process.env.TELEGRAM_WEBHOOK_SECRET
  if (secret && req.headers.get('x-telegram-bot-api-secret-token') !== secret) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 })
  }

  const body = await req.json()

  const cq = body?.callback_query
  if (cq?.id) {
    const cbChat = cq.message?.chat?.id ?? cq.from?.id
    const allowedChat = process.env.TELEGRAM_ALLOWED_CHAT_ID
    if (allowedChat && cbChat?.toString() !== allowedChat) {
      return NextResponse.json({ ok: true })
    }
    waitUntil(processCallback(cq))
    return NextResponse.json({ ok: true })
  }

  const message = body?.message
  if (!message?.text) return NextResponse.json({ ok: true })

  const chatId: number = message.chat?.id
  const text: string   = message.text

  const allowed = process.env.TELEGRAM_ALLOWED_CHAT_ID
  if (allowed && chatId?.toString() !== allowed) {
    return NextResponse.json({ ok: true })
  }

  waitUntil(processMessage(chatId, text))
  return NextResponse.json({ ok: true })
}
