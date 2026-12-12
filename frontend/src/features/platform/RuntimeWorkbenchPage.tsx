import { Card, Col, Row, Space, Typography } from 'antd'
import { Link } from 'react-router-dom'

const { Paragraph, Title, Text } = Typography

/** 运行工作台轻量入口，帮助用户选择单员工或团队运行方式。 */
export function RuntimeWorkbenchPage() {
  return (
    <section className="management-page runtime-launcher" aria-label="运行工作台">
      <Text className="eyebrow">运行 / 开始一次任务</Text>
      <Title level={2}>运行工作台</Title>
      <Paragraph>
        选择合适的运行方式。你可以直接和一个数字员工对话，也可以把多步骤任务交给团队拆分执行。
      </Paragraph>
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card className="runtime-launcher-card" title="数字员工对话" extra={<Text type="secondary">SINGLE_AGENT</Text>}>
            <Space direction="vertical" size={12}>
              <Paragraph>适合单个专家任务、持续追问和快速答复。对话固定员工版本、运行配置与会话历史。</Paragraph>
              <Text type="secondary">可查看运行状态、工具调用、审批和结果。</Text>
              <Link className="ant-btn ant-btn-primary" to="/enterprise/employee-chat">打开数字员工对话</Link>
            </Space>
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card className="runtime-launcher-card" title="团队协作" extra={<Text type="secondary">TEAM</Text>}>
            <Space direction="vertical" size={12}>
              <Paragraph>适合需要拆分、并行执行或结果汇总的任务。Router 先生成计划，确认后由 Scheduler 分配任务。</Paragraph>
              <Text type="secondary">可查看任务、成员活动、Worker Pool 和团队产物。</Text>
              <Link className="ant-btn ant-btn-primary" to="/enterprise/team-collaboration">打开团队协作</Link>
            </Space>
          </Card>
        </Col>
      </Row>
      <Paragraph className="runtime-launcher-note">
        团队和成员配置请前往 <Link to="/enterprise/teams">团队管理</Link>。本页不汇总跨单聊与团队的运行列表。
      </Paragraph>
    </section>
  )
}
