# SatyaSetu AI — Privacy Policy

**Effective date:** 30 December 2026
**Contact:** [sarthakkashyap2025@gmail.com](mailto:sarthakkashyap2025@gmail.com)

SatyaSetu AI ("the app", "we") is a free, student-first AI placement and career preparation tool, built as an educational and portfolio project. It offers ResumeGrill (resume builder and interview grill), an AI Interviewer, VaaniSetu voice practice, a Personal Study KB that answers questions over your own PDFs with citations, a study and coding assistant, and Image Studio. This page explains, plainly, what data the app handles, where it goes and how you can remove it.

We do not sell your data. We do not show ads. The app contains no analytics or tracking code, and Streamlit's own usage statistics are turned off.

## 1. What we collect

**If you sign in with Google**, we receive your **email address**, your **name**, Google's account ID for you (the `sub` value) and whether your email is verified. The app does **not** read, use or save your Google profile photo, contacts, Drive or any other Google data, and it does not store Google access or refresh tokens. Streamlit keeps a signed sign-in cookie in your browser, which may hold the identity details Google returns, until you sign out.

**If you create a SatyaSetu account**, we store your full name, your email address, an internal username made from it (older accounts chose their own) and your password. The password is stored only as a salted scrypt hash, never as plain text. Recovery codes are hashed the same way.

**Staying signed in.** After you sign in with your email and password, your browser keeps a cookie named `ss_session` for up to **30 days**, so a reload or a new tab keeps you signed in. It holds only a random token: no name, email, account ID or password. The server stores only a one-way hash of that token, and **Sign out** deletes it at once, which ends that sign-in on every server. Changing your password signs out your other browsers.

**Forgot password codes.** When you ask for a code, we email a 6-digit code to the address you typed, if an account uses it. To send it, your email address and the code go to the email service the operator has set up: **Gmail (Google)** or another SMTP provider, or **Resend** (see section 3). We store only a hash of the code and a one-way hash of the email address, with the time, the number of tries and whether the code was used. A code works once, for 10 minutes; these records are deleted after a day.

**When you use the app while signed in**, we store:

- **Chats.** Your prompts and the AI's answers, with their sources, are saved in full so you can reopen them. The names of attached files are saved too.
- **Your saved items.** Projects, custom assistants ("teammates"), automations, saved artifacts and profile settings (including the optional "About you" and "Department" text).
- **A profile photo**, only if you upload one. Other members can see it.
- **Usage records.** For each request we record the feature, the model, response time and token counts. These records contain **no prompt or answer text**.
- **Uploaded PDFs.** See section 4: they go to your own Personal Knowledge Base, which only you can see and search.

Voice recordings, generated images and Image Studio prompts are kept only for your current session. They are not saved to the database. A voice practice transcript is saved only if you choose **Save to Artifacts**.

**ResumeGrill** keeps your resume form, uploaded resume, design choices, generated interview questions and Grill Assistant chat only for your current session, for members and guests alike. None of it is written to the database or to disk. Replies you save with **Save Reply to Prep Kit** go only into the Prep Kit files you download.

**AI Interviewer** keeps your resume, interview settings, questions, answers, scores and report only for your current session, for members and guests alike. None of it is written to the database or to disk; the PDF and Markdown reports are built in memory when you download them. Your name, email, phone number and profile links are removed from the resume, and from your answers, before anything is sent to an AI service. Spoken answers are sent to Groq for speech-to-text, like any voice input.

The interviewer's optional **camera monitor is off by default**. When you switch it on, your browser asks for camera permission (video only, never the microphone through this feature). **The video never leaves your browser**: it is analysed on your device by an open-source face model, and it is never uploaded, recorded or saved. Only four anonymous percentages (face presence, eye contact, composed expression, head stability) and a sample count are passed to the app when you click **End Interview & Evaluate**, to show in your report. To run the face model, your browser downloads its code from the jsDelivr CDN and the model file from Google's storage servers (see section 3); no image or video is sent to them.

**Your own API key (optional).** When the shared free quota runs low you can paste your own free Groq or Google Gemini key (Plugins, or the quota notice). It is kept **only in the server's memory for your current browser session**: never written to the database, to disk, to a log or to the address bar, and shown back only masked (the last 4 characters). While it is on, your questions go to Groq or Gemini **with your key**, so that provider handles them under your own account and its terms. It is gone when you click **Clear my key**, close the tab or the server restarts.

**Automations** you create run on a schedule on our server, even while you are signed out. Each run sends its saved prompt to the AI services in section 3 and saves the result to your chats.

## 2. Guest Mode

"Continue as Guest" needs no sign-up. A guest's chats, settings and other items are held **in the server's memory for that session only**. They are never written to the database or to disk, and they disappear when you close the tab, click "Exit Guest Mode" or the server restarts. Guests have no Personal Knowledge Base and cannot add or delete documents: they can only read the shared sample documents, and a PDF a guest attaches is read for that answer only.

Two honest caveats apply to guests:

- A guest's prompts are still sent to the third-party AI services listed in section 3, just like a signed-in user's.
- The first question of a conversation, if answered from the shared sample documents, may be kept in the answer cache that all guests share (section 5).

## 3. Third-party services that process your prompts

The app runs on free tiers of outside services. To answer you, it sends data to them. Each provider handles that data under its own privacy policy.

| Service | What it receives | When |
|---|---|---|
| **Groq** | Your question and recent chat turns, the text of files you attach, passages from documents and web results, and your profile, project and teammate instructions. Also your **voice recordings**, for speech-to-text (Whisper). In ResumeGrill: the text of the resume you grill (with emails, phone numbers, profile links and the name at the top removed first), your optional target role and job description, and the bullet points or details you ask the AI to polish. In the ResumeGrill **Grill Assistant** chat: the same redacted resume text, the interview questions and answers generated for it, your chat message and up to 6 earlier messages and replies of that chat (each with emails, phone numbers, profile links and your name removed). In the **AI Interviewer**: the redacted resume text, your target role, candidate level, optional job description and interview language, each question and your answer (typed, or transcribed from your recording; redacted the same way), and a short summary of the earlier turns. Long chats in the Assistant and the Grill Assistant send older turns as a short summary instead of in full. | Every chat or search answer, every voice turn and every automation run; in ResumeGrill only when you click an AI button, "Grill my resume" or send a Grill Assistant message; in the AI Interviewer for every question, answer and the final report |
| **Google Gemini** (Google AI) | The same prompt content as Groq | When it is selected, or as a backup when Groq is unavailable |
| **Cloudflare Workers AI**, **SambaNova Cloud**, **OpenRouter** (optional) | The same prompt content as Groq | Only if the operator has added that provider's key, and only as a last-resort backup when Groq and Gemini are busy or unavailable. None is configured by default. OpenRouter's free models are run by third-party hosts whose data policies differ (some may log prompts or use them for training), so it is the last backup tried |
| **Cohere** (optional) | Your search question and the text of up to 12 candidate passages from your Knowledge Base (your own documents and the shared sample documents) | Only if the operator has added a Cohere key: it re-orders the passages before an answer is written. Not configured by default |
| **DuckDuckGo** | A search query based on your question, sent from our server (not from your device) | In Assistant and Voice, web search is on by default and can be switched off under Plugins. In Search mode, with both tools on (the default), the app decides automatically: it uses the web for questions about outside information and in Deep mode. Untick **Web search** in the Assistant ⌄ menu (or on the Plugins page) and no query is sent to DuckDuckGo at all, in Search mode too; with only the Knowledge base on, answers come from your documents alone. Scheduled Search automations always make the automatic choice (both tools on). |
| **Hugging Face** (and its partner inference providers) | Your Image Studio prompt, or its AI-enhanced version | When you generate an image |
| **Pollinations.ai** | Your Image Studio prompt (or its enhanced version), placed in a web address | When Hugging Face is not set up or fails |
| **Microsoft Edge text-to-speech** | The text of the AI's spoken reply | When the Voice page reads an answer aloud |
| **Google Fonts** | Your IP address and browser details (your browser loads the app's fonts) | Each page load |
| **jsDelivr CDN** and **Google Cloud Storage** | Your IP address and browser details (your browser downloads the open-source MediaPipe face-model code and model file). No image, video or interview text | Only when you switch on the AI Interviewer's camera monitor |
| **Gmail / SMTP provider** or **Resend** (email delivery) | Your email address, your display name and the 6-digit code, inside the verification email. Never a password, prompt or chat | Only when you click **Send verification code** or **Resend code** under "Forgot password?", for an email that has an account |

Your name and email address are **not** sent to the AI services above. Image Studio's "Enhance prompt" option is on by default. While it is on, your image idea is first sent to Groq or Gemini to be rewritten.
Please do not enter passwords, financial data, health data or other sensitive personal information in prompts.

## 4. Your Personal Knowledge Base

Every signed-in user has a **Personal Knowledge Base**. A PDF you upload, either on the Knowledge base page or by attaching it to a search, is tagged with your internal account ID (never your name or email) and added to your base only. Your searches, answers, citations, cached answers, document lists and counts use **your documents plus the shared sample documents**, and never another user's documents. Another user who uploads a file with the same name gets a separate copy; yours is not replaced. Your automations search the same documents you do.

The **shared sample documents** are readable by everyone, labelled "Shared (read-only)", and only an admin can delete them. Documents added before personal Knowledge Bases existed (and documents added through the developer API) count as shared.

You can delete your own documents on the Knowledge base page; guests cannot add or delete anything. Deleting a document removes its text and search vectors, the file on the server and its backup copy in Supabase Storage. If the backup can't be reached at that moment, the file is recorded as deleted so it is never restored, and the backup copy is removed at the next attempt.

Personal documents are kept apart by the app, not encrypted per user: the operator, who runs the server and holds the storage credentials, can technically access them (section 5). Text from your documents is sent to the AI services in section 3 when it is used to answer you.

## 5. Where data is stored

- **Hosting:** the app runs on Streamlit Community Cloud.
- **Accounts and chats:** stored in **Supabase Postgres**, over an encrypted connection, when a database is configured. Otherwise they sit in a local file that is wiped whenever the server restarts.
- **Uploaded PDFs:** stored on the server in a folder per account and, when enabled, backed up to a private **Supabase Storage** bucket under the same per-account folder. Their text and search vectors are stored in the search index (**Qdrant**, local or Qdrant Cloud), each tagged with the owner's internal account ID so searches only read the owner's own documents and the shared ones.
- **Answer cache and rate limits:** when a conversation's first question is answered from the Knowledge Base, the question text and the full answer are cached for up to **6 hours**. The cache is kept per Knowledge Base: a signed-in user's cached answer is shown only to that same account when they ask the same question again, and an answer from the shared sample documents alone may be shown to any guest who asks the same question. Rate-limit counters hold only a count and an internal ID: no IP address and no text. The daily quota counters (requests, heavy jobs, estimated tokens, cache hits and the number of active users) hold only counts and a short one-way hash of an internal ID: no name, email, IP address or text; they expire about an hour after the UTC day ends. All of them live in server memory or, when enabled, in **Upstash Redis**.

Data is not encrypted end to end. The operator, who holds the database credentials, can technically access stored data. The app does not let admins read other members' chats. An admin can see the member list: display name, username, sign-in type, last sign-in, role and profile photo.

## 6. How long we keep data, and your choices

We keep account data and chats until you delete them. There is no automatic expiry. In the app you can:

- delete any chat, project, artifact, automation or teammate. Deleting a project keeps its chats.
- **download your data** as a ZIP file (Profile → Data);
- **delete your account** (Profile → Data). This erases your account, chats, saved items, usage records and profile photo.

Deleting your account does **not** yet remove the PDFs in your Personal Knowledge Base: delete them on the Knowledge base page (section 4) first. No other user can see them in the meantime. To have a document removed for you, or for any other privacy request, email **sarthakkashyap2025@gmail.com**. We will act on it manually.

## 7. Google user data

We use the information received from Google Sign-In (email, name, account ID, verification status) **only** to create your account, sign you in and show your name in the app. It is not sold, not used for advertising, not shared with the AI providers listed above and not used to train AI models. SatyaSetu AI's use of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements.

## 8. Children

SatyaSetu AI is not directed at children under 13 and should not be used by them.

## 9. Changes

We may update this policy as the app changes. The effective date above shows the latest version. The version history of this file is public on GitHub.

## 10. Contact

Questions or requests: **[sarthakkashyap2025@gmail.com](mailto:sarthakkashyap2025@gmail.com)**
