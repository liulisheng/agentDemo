import { Typography } from 'antd'

import { DefaultRuntimeEnvironment } from './DefaultRuntimeEnvironment'

const { Paragraph, Text, Title } = Typography

/** 运行环境作为平台配置入口，独立管理默认绑定和执行方案。 */
export function RuntimeEnvironmentPage() {
  return (
    <section className="management-page runtime-environment-page">
      <header className="management-page-header">
        <div>
          <Text className="management-eyebrow">平台配置</Text>
          <Title level={2}>运行环境</Title>
          <Paragraph>管理默认执行引擎、模型、回答策略与执行方案版本。</Paragraph>
        </div>
      </header>
      <DefaultRuntimeEnvironment />
    </section>
  )
}
