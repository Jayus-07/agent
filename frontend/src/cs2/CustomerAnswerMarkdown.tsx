'use client'

import ReactMarkdown, { type Components } from 'react-markdown'
import remarkBreaks from 'remark-breaks'
import remarkGfm from 'remark-gfm'

function safeReferenceLabel(label: string): string | null {
  const normalized = label.trim().replace(/[\t ]+/g, ' ')
  if (
    !normalized
    || normalized.length > 40
    || /[\\/<>\[\]{}]/.test(normalized)
    || /\.(?:md|pdf|docx?|xlsx?)\b/i.test(normalized)
    || /(?:相关度|相似度|评分|分数|score|similarity|relevance|参考来源|参考文献|引用)/i.test(normalized)
    || /[0-9a-f]{10,}/i.test(normalized)
    || /\d/.test(normalized)
    || !/[\u4e00-\u9fff]/.test(normalized)
  ) return null

  return normalized
}

function normalizeCustomerAnswer(content: string): string {
  const referenceHeader = /(?:^|[\r\n]|---[\t ]*)(?:[\t ]*#{1,6}[\t ]*)?参考(?:文献|来源)[\t ]*[:：]?/im
  const cautionText = '（以上信息仅供参考，如有疑问建议联系人工客服确认。）'
  const cautionMatch = new RegExp(`${cautionText}\\s*$`).exec(content)
  const cautionSuffix = cautionMatch ? cautionText : ''
  const sourceContent = cautionMatch?.index !== undefined
    ? content.slice(0, cautionMatch.index)
    : content
  const headerMatch = referenceHeader.exec(sourceContent)
  let sourceNames: string[] = []
  let answer = sourceContent

  if (headerMatch?.index !== undefined) {
    const referenceSection = sourceContent.slice(headerMatch.index)
    sourceNames = Array.from(
      referenceSection.matchAll(/(?:^|[\r\n\t ])(?:\d{1,2}[.、]|[-*])[\t ]+\*\*[^*\r\n]+\*\*[\t ]*\(([^)\r\n]{1,80})\)/gm),
      (match) => safeReferenceLabel(match[1] ?? '') ?? '',
    ).filter(Boolean)
    answer = sourceContent.slice(0, headerMatch.index)
  }

  answer = answer
    .replace(/\[E\d+\]/gi, '')
    .replace(/\[已过滤\]/g, '')
    .replace(/(?<=[：:])\s*(?=\d{1,2}[.、](?!\d))/g, '\n')
    .replace(/(?<=[。！？])\s*(?=\d{1,2}[.、](?!\d))/g, '\n')
    .replace(/(?<=[。！？])\s*(?=[\u4e00-\u9fff]{2,10}[：:])/g, '\n\n')
    .replace(/(^|\n)(\s*\d{1,2})[.、](?!\d)(?=\S)/g, '$1$2. ')
    .replace(/(^|\n)([\u4e00-\u9fff]{2,10}[：:])/g, '$1**$2** ')
    .replace(/(?:\n[\t ]*---[\t ]*)+$/g, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()

  if (sourceNames.length && !answer.includes('**参考资料**')) {
    const references = Array.from(new Set(sourceNames)).slice(0, 5)
    answer = `${answer}\n\n**参考资料**\n\n${references.map((name) => `- ${name}`).join('\n')}`
  }

  if (cautionSuffix) answer = `${answer.trimEnd()}\n\n${cautionSuffix}`

  return answer
}

const components: Components = {
  h1: ({ children }) => <h2 className="my-2 text-[15px] font-semibold leading-snug first:mt-0">{children}</h2>,
  h2: ({ children }) => <h2 className="my-2 text-[15px] font-semibold leading-snug first:mt-0">{children}</h2>,
  h3: ({ children }) => <h3 className="my-1.5 text-[14px] font-semibold leading-snug first:mt-0">{children}</h3>,
  p: ({ children }) => <p className="my-1.5 first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-1.5 list-disc space-y-0.5 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="my-1.5 list-decimal space-y-0.5 pl-5">{children}</ol>,
  li: ({ children }) => <li className="pl-0.5">{children}</li>,
  blockquote: ({ children }) => (
    <blockquote className="my-2 border-l-2 border-slate-300 pl-3 text-slate-600">
      {children}
    </blockquote>
  ),
  a: ({ href, children }) => href
    ? <a href={href} target="_blank" rel="noopener noreferrer" className="text-indigo-700 underline underline-offset-2">{children}</a>
    : <>{children}</>,
  img: ({ alt }) => alt ? <span>{alt}</span> : null,
  table: ({ children }) => (
    <div className="my-2 max-w-full overflow-x-auto">
      <table className="min-w-full border-collapse text-left text-[12px]">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border border-slate-200 bg-slate-50 px-2 py-1 font-semibold">{children}</th>,
  td: ({ children }) => <td className="border border-slate-200 px-2 py-1 align-top">{children}</td>,
  pre: ({ children }) => (
    <pre className="my-2 max-w-full overflow-x-auto rounded-lg bg-slate-100 p-2 text-[12px] leading-relaxed">
      {children}
    </pre>
  ),
  code: ({ children, className }) => (
    <code className={className ?? 'rounded bg-slate-100 px-1 py-0.5 text-[12px]'}>
      {children}
    </code>
  ),
}

export default function CustomerAnswerMarkdown({ content }: { content: string }) {
  return (
    <div className="cs-answer-markdown min-w-0 break-words text-[14px] leading-[1.7]">
      <ReactMarkdown remarkPlugins={[remarkGfm, remarkBreaks]} components={components}>
        {normalizeCustomerAnswer(content)}
      </ReactMarkdown>
    </div>
  )
}
