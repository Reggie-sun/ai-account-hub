import type { PlatformId } from '../types';

interface BrandIconProps {
  platform: PlatformId | 'hub';
  size?: number;
  className?: string;
}

const SRC_MAP: Record<PlatformId | 'hub', string> = {
  claude: '/brands/claude.svg',
  gpt: '/brands/openai.svg',
  antigravity: '/brands/antigravity.png',
  hub: '/brands/app-icon.svg',
};

export function BrandIcon({ platform, size = 18, className = '' }: BrandIconProps) {
  return (
    <img
      src={SRC_MAP[platform]}
      alt=""
      aria-hidden="true"
      width={size}
      height={size}
      className={`shrink-0 select-none object-contain ${platform === 'antigravity' ? 'rounded-[4px]' : ''} ${className}`}
      style={{ width: size, height: size }}
    />
  );
}
