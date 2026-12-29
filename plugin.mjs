import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'dsh-novel-proofread'
export const version = '1.1.1'

// Declare services this plugin needs from the host.
// DSH starts the injected scope only when these services are active,
// and tears it down with them — so the plugin works in every session.
export const inject = ['tools', 'llm']

const PYTHON = () => process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3')

/**
 * Build the novel-proofread tool definition.
 * The model invokes it to run Chinese web-novel txt proofreading locally.
 */
function buildProofreadTool(skillDir) {
  const mainScript = join(skillDir, 'proofread.py')

  return {
    id: 'novel-proofread',
    name: '小说校对',
    description:
      '中文网络小说 txt 一站式校对技能：广告/屏蔽字/乱码/章节结构/重复段落/标点/错别字三维度校对，纯本地运行，不上传任何数据。\n' +
      '可用子命令：prepare / init / scan / ctx / judge / apply / pending / confirm / resolve / renumber / diff / finalize。\n' +
      '使用前请先运行 prepare 检查文件，再 init 生成批次码和备份，scan 产出候选清单，' +
      '随后在对话中逐条判定，最后 apply 修改。',
    inputSchema: {
      type: 'object',
      properties: {
        command: {
          type: 'string',
          enum: [
            'prepare', 'init', 'scan', 'ctx', 'judge', 'apply',
            'pending', 'confirm', 'resolve', 'renumber', 'diff', 'finalize'
          ],
          description: '要执行的校对子命令'
        },
        file: {
          type: 'string',
          description: '要校对的 txt 文件路径（prepare/init/scan/apply/diff/finalize 需要）'
        },
        meta: {
          type: 'string',
          description: '批次信息 JSON 路径（scan/judge/apply/pending/confirm/resolve/renumber/diff/finalize 需要）'
        },
        args: {
          type: 'string',
          description: '透传给 proofread.py 的额外参数字符串'
        }
      },
      required: ['command']
    },
    async execute(args, exec) {
      const { command, file, meta, args: extraArgs } = args
      const cmd = [mainScript, command]

      if (file) cmd.push('--file', file)
      if (meta) cmd.push('--meta', meta)
      if (extraArgs) cmd.push(...extraArgs.split(/\s+/).filter(Boolean))

      return runPython(cmd, `proofread.py ${command}`)
    },
    presentCall: (args) => ({
      card: 'generic',
      title: '小说校对：' + (args?.command || ''),
      kind: 'tool',
      rawInput: args
    })
  }
}

/**
 * Build the duokan-epub tool definition.
 * The model invokes it to turn txt/docx/pdf/md/zip manuscripts into
 * Duokan-style EPUB ebooks (extract -> build_epub -> preview).
 */
function buildDuokanTool(skillDir) {
  const scriptsDir = join(skillDir, 'duokan-epub', 'scripts')

  return {
    id: 'duokan-epub',
    name: '多看 EPUB 制作',
    description:
      '把 txt / docx(Word) / pdf / md / zip 书稿制作成排版精美、适配「多看阅读」的 EPUB 电子书，' +
      '并输出手机版多看日间/夜间预览拼图（preview_grid.png）。纯本地运行，不上传任何数据。\n' +
      '可用子命令：extract（抽取为中间稿 book.md）/ build（构建 EPUB）/ preview（生成预览拼图）。\n' +
      '依赖：Python 3.8+，需 pip 安装 pymupdf mammoth charset-normalizer cn2an natsort pyyaml ' +
      'pillow fonttools beautifulsoup4 lxml（预览还需 playwright 与 epubcheck/Java）。\n' +
      '流程：extract 抽取 → 复核润色 book.md → build 构建 EPUB → preview 预览 → 交付 epub + 预览图 + 制作说明。',
    inputSchema: {
      type: 'object',
      properties: {
        command: {
          type: 'string',
          enum: ['extract', 'build', 'preview'],
          description: '要执行的多看 EPUB 子命令'
        },
        file: {
          type: 'string',
          description: '输入文件路径（extract：书稿 txt/docx/pdf/md/zip；build：work/book.md；preview：out/书名.epub），作为脚本第一个位置参数'
        },
        args: {
          type: 'string',
          description: '透传给脚本的额外参数字符串（如 "-o work/ --title 书名 --author 作者"）'
        }
      },
      required: ['command']
    },
    async execute(args, exec) {
      const { command, file, args: extraArgs } = args
      const mainScript = join(scriptsDir, `${command}.py`)
      const cmd = [mainScript]

      if (file) cmd.push(file)
      if (extraArgs) cmd.push(...extraArgs.split(/\s+/).filter(Boolean))

      return runPython(cmd, `duokan ${command}`)
    },
    presentCall: (args) => ({
      card: 'generic',
      title: '多看 EPUB：' + (args?.command || ''),
      kind: 'tool',
      rawInput: args
    })
  }
}

/** Spawn a Python script and collect stdout/stderr. */
async function runPython(cmd, label) {
  const python = PYTHON()
  const { spawn } = await import('node:child_process')
  return new Promise((resolve, reject) => {
    const child = spawn(python, cmd, { encoding: 'utf8' })
    let stdout = ''
    let stderr = ''
    child.stdout.on('data', (d) => { stdout += d.toString() })
    child.stderr.on('data', (d) => { stderr += d.toString() })
    child.on('close', (code) => {
      if (code === 0) {
        resolve({ ok: true, output: stdout.trim(), stderr: stderr.trim() })
      } else {
        reject(new Error(`${label} exited ${code}: ${stderr.trim() || stdout.trim()}`))
      }
    })
    child.on('error', (err) => reject(new Error(`${label} failed to start: ${err.message}`)))
  })
}

export function apply(ctx, config = {}) {
  const __dirname = fileURLToPath(new URL('.', import.meta.url))
  const skillDir = __dirname

  // Expose skill directories on ctx for direct access
  Object.defineProperty(ctx, 'novelProofreadSkillDir', {
    value: join(skillDir, 'scripts'),
    enumerable: true,
    configurable: false
  })
  Object.defineProperty(ctx, 'duokanSkillDir', {
    value: join(skillDir, 'duokan-epub'),
    enumerable: true,
    configurable: false
  })

  // Register the tools so they reach the model on every request
  if (typeof ctx.tools?.register === 'function') {
    for (const tool of [buildProofreadTool(skillDir), buildDuokanTool(skillDir)]) {
      try {
        ctx.tools.register(tool)
      } catch (error) {
        console.error(`[dsh-novel-proofread] registration skipped: ${error}`)
      }
    }
  }
}
