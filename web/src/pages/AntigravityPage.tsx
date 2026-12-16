import { CheckCircle2, Globe, Layers, Plug } from 'lucide-react';
import type { PlatformSnapshot } from '../types';
import { BrandIcon } from '../components/BrandIcon';
import { StatusBadge } from '../components/StatusBadge';

interface AntigravityPageProps {
  platform: PlatformSnapshot;
}

export function AntigravityPage({ platform }: AntigravityPageProps) {
  const planned = platform.planned;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className="flex h-9 w-9 items-center justify-center rounded-[9px] border"
            style={{ backgroundColor: 'var(--bg-surface)', borderColor: 'var(--border-subtle)' }}
          >
            <BrandIcon platform="antigravity" size={20} />
          </div>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-[20px] font-semibold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
                Antigravity 账号管理
              </h1>
              <StatusBadge status="planned" label="待接入" />
            </div>
            <p className="mt-0.5 text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
              已预留完整的模块化平台适配层与统一 UI 入口，待后续反重力账号管理系统就绪后直接对接。
            </p>
          </div>
        </div>
      </header>

      {/* Local Detection + Architecture Summary */}
      <section className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
        <div className="flex flex-col gap-2 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2.5">
            <Plug size={15} style={{ color: 'var(--status-info)' }} aria-hidden="true" />
            <span className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>
              适配层注册状态
            </span>
          </div>
          <span className="font-mono-data text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
            {planned?.adapter_file || 'hub/adapters/antigravity.py'} · {platform.platform.version}
          </span>
        </div>

        <div className="flex flex-col gap-2 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2.5">
            <Layers size={15} style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
            <span className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>
              本机桌面环境探测（只读）
            </span>
          </div>
          <span className="font-mono-data text-[12.5px]" style={{ color: 'var(--text-secondary)' }}>
            {planned?.local_env.detected_path
              ? `已检测到 ${planned.local_env.detected_path}`
              : planned?.local_env.desktop_entry_present
                ? '已检测到桌面入口'
                : '未检测到安装路径'}
          </span>
        </div>

        <div className="flex flex-col gap-2 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2.5">
            <Globe size={15} style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
            <span className="text-[13.5px] font-medium" style={{ color: 'var(--text-primary)' }}>
              桌面代理出口 IP（只读探测）
            </span>
          </div>
          <span className="font-mono-data text-[12.5px]" style={{ color: 'var(--text-primary)' }}>
            {platform.egress?.ip
              ? `${platform.egress.ip}${platform.egress.probed_ip ? '（已实测）' : ''} · ${platform.egress.proxy || ''}`
              : platform.egress?.proxy || '未检测到专用代理配置'}
          </span>
        </div>
      </section>

      {/* Planned Unified Table Preview (Honest Empty State) */}
      <section className="space-y-2.5">
        <h2 className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
          统一账号视图结构（待接入）
        </h2>
        <div className="hub-surface overflow-x-auto">
          <table className="w-full min-w-[780px] border-collapse text-left">
            <thead>
              <tr
                className="border-b text-[12px] font-medium"
                style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)', backgroundColor: 'var(--bg-subtle)' }}
              >
                {(planned?.planned_columns || ['账号编号', '账号名称', '套餐', '5 小时额度', '周额度', '积分余额', '重置时间', '运行状态', '操作']).map((col) => (
                  <th key={col} scope="col" className="px-3.5 py-2.5 whitespace-nowrap">
                    {col}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                <td colSpan={9} className="px-6 py-10 text-center">
                  <div className="mx-auto max-w-[440px] space-y-1.5">
                    <div className="text-[14px] font-medium" style={{ color: 'var(--text-primary)' }}>
                      Antigravity 后端暂未接入
                    </div>
                    <p className="text-[12.5px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                      此页面不展示任何虚构账号或伪造额度。接入后将自动复用现有表格交互、额度进度条、右侧详情抽屉、独立调度控制与运行日志。
                    </p>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      {/* Adapter Contract Checklist */}
      <section className="space-y-2.5">
        <h2 className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
          扩展适配层接口契约（PlatformAdapter）
        </h2>
        <div className="hub-surface divide-y overflow-hidden" style={{ borderColor: 'var(--border-subtle)' }}>
          {(planned?.contract_methods || []).map((item) => (
            <div
              key={item.method}
              className="flex flex-col gap-1.5 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <div className="flex items-center gap-2.5">
                <CheckCircle2 size={14} style={{ color: 'var(--status-info)' }} aria-hidden="true" />
                <code className="font-mono-data text-[12.5px] font-medium" style={{ color: 'var(--text-primary)' }}>
                  {item.method}
                </code>
              </div>
              <div className="flex items-center gap-3 text-[12.5px]">
                <span style={{ color: 'var(--text-secondary)' }}>{item.role}</span>
                <span className="hub-tag">{item.status}</span>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
