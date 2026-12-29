import { ArrowLeftOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { Alert, Button, Card, Checkbox, Form, Input, InputNumber, List, Popconfirm, Select, Space, Steps, Typography } from 'antd';
import { useEffect, useRef, useState } from 'react';

import { API_BASE, ApiError } from './api';
import type { AuthSession } from './types';

type Kind = 'claim' | 'insurance';
type Values = Record<string, string | number>;
// 两类候选项共用展示组件。保单用 policy_id 标识，投保选项还要区分费率计划和推荐方案明细。
interface Choice {
  name: string;
  product_id: number;
  plan_code?: string;
  plan_name?: string;
  item_id?: string;
  recommendation?: string;
  required_params?: string[];
  policy_id?: string;
  number?: string;
  start?: string;
  end?: string;
}
// 后端把当前中断的内容和 ID 一起返回。kind 决定显示哪种表单，confirmation_id 用于恢复这一步。
interface Prompt {
  kind: string;
  confirmation_id: string;
  choice?: Choice;
  options?: Choice[];
  form?: Values;
  required?: Record<string, string>;
  uploaded?: string[];
  materials?: string[];
  quote?: { message: string; premium: string };
  expires_at?: string;
  error?: string;
  notice?: string;
}
// 列表只有申请摘要。详情可能附带待处理的中断，已结束的申请则返回业务回执。
interface Application {
  application_id: string;
  workflow_type: Kind;
  status: string;
  current_step?: string;
  updated_at: string;
  interrupt?: Prompt;
  result?: { message: string; policy_number?: string; claim_number?: string; order_number?: string };
}
interface Props {
  session: AuthSession;
  onBack: () => void;
  onSessionExpired: () => void;
}

const titles: Record<string, string> = {
  claim: '理赔申请', insurance: '投保申请', select_product: '选择产品', select_policy: '选择保单',
  insured_form: '投保信息', accident_form: '事故信息', materials: '上传材料',
  order_confirmation: '确认报价', claim_confirmation: '确认申请', demo_payment: '模拟支付',
  submitted: '已提交', cancelled: '已取消', completed: '已出单', blocked: '无法继续',
  draft: '草稿', retryable: '待恢复',
};
// 这些步骤只用于显示进度，节点跳转和退回修改由后端 LangGraph 决定。
const steps = {
  insurance: ['select_product', 'insured_form', 'order_confirmation', 'demo_payment'],
  claim: ['select_policy', 'accident_form', 'materials', 'claim_confirmation'],
};
const labels: Record<string, string> = {
  age: '年龄', gender: '性别', social_security: '社保', coverage_amount: '保额（元）',
  occupation_class: '职业类别', deductible: '免赔额（元）', payment_period: '缴费期',
  coverage_period: '保障期', accident_date: '出险日期', accident_type: '事故类型',
  total_expense: '总费用（元）', medical_reimbursement: '医保报销（元）',
};
// 下拉框提交后端约定的枚举值，确认页用同一份映射还原中文名称。
const options: Record<string, Record<string, string>> = {
  gender: { female: '女', male: '男' }, social_security: { yes: '有', no: '无' },
  accident_type: { accident: '意外', illness: '疾病' },
  payment_period: { annual: '年缴', single: '趸缴', '20y': '20 年交' },
  coverage_period: { '1y': '1 年', lifetime: '终身' },
  occupation_class: Object.fromEntries([1,2,3,4,5,6].map(n => [String(n), n + ' 类'])),
};

// 投保表单读取费率计划要求的字段，理赔表单使用固定的事故信息字段。
function Fields({ prompt, submit }: { prompt: Prompt; submit: (data: Values) => void }) {
  const insurance = prompt.kind === 'insured_form';
  const fields = insurance ? prompt.choice?.required_params ?? []
    : ['accident_date', 'accident_type', 'total_expense', 'medical_reimbursement'];
  return (
    // 修改时回填上一次提交的值。勾选框只在页面校验，投保时向接口传递演示声明。
    <Form layout="vertical" initialValues={prompt.form} onFinish={({ consent, ...values }) =>
      submit(insurance ? { ...values, declaration: 'demo_self' } : values)}>
      {fields.map(field => (
        <Form.Item key={field} name={field} label={labels[field] ?? field}
          rules={[{ required: true, message: '请填写此项' }]}>
          {options[field] ? <Select options={Object.entries(options[field]).map(([value, label]) => ({value,label}))} />
            : field === 'accident_date' ? <Input type="date" />
            : <InputNumber min={0} precision={field === 'age' ? 0 : 2} style={{width:'100%'}} />}
        </Form.Item>
      ))}
      {insurance && <Form.Item name="consent" valuePropName="checked"
        rules={[{ validator: (_, v) => v ? Promise.resolve() : Promise.reject(new Error('请先阅读并确认')) }]}>
        <Checkbox>我使用虚构的本人资料试算，了解此次操作不涉及真实核保或支付</Checkbox>
      </Form.Item>}
      <Button type="primary" htmlType="submit">{insurance ? '试算保费' : '下一步'}</Button>
    </Form>
  );
}

// 根据当前中断渲染候选项、表单、附件清单或确认页。所有分支共用提交和上传回调。
function CurrentStep({ prompt: p, submit, upload, preferred }: {
  prompt: Prompt;
  submit: (data: Values) => void;
  upload: (key: string, file: File) => void;
  preferred: string | null;
}) {
  // 只回传所选记录的标识。产品名称、保障期间和费率等信息由服务端核对。
  if (p.options) return <Space direction="vertical" style={{width:'100%'}}>
    {p.options.map((o, i) => (
      <Card size="small" key={i} title={o.name}>
        <p>{o.policy_id ? o.number + ' · ' + o.start + ' 至 ' + (o.end || '未标注')
          : [o.recommendation, o.plan_name].filter(Boolean).join(' · ')}</p>
        <Button type={preferred && o.item_id === preferred ? 'primary' : 'default'}
          onClick={() => submit(o.policy_id ? {policy_id:o.policy_id} : {
            product_id:o.product_id, plan_code:o.plan_code!, ...(o.item_id ? {item_id:o.item_id} : {}),
          })}>选择{o.item_id && o.item_id === preferred ? '此方案项' : ''}</Button>
      </Card>
    ))}
  </Space>;
  if (p.kind === 'insured_form' || p.kind === 'accident_form') return <Fields prompt={p} submit={submit} />;
  // 上传文件不推进节点，所有类别都上传后再显式请求服务端复核。
  if (p.kind === 'materials') return <>
    <p>上传虚构的 PDF、PNG 或 JPEG，每份不超过 5 MB。系统只检查材料类别是否齐全。</p>
    {Object.entries(p.required ?? {}).map(([key,label]) =>
      <label key={key}>{label} · {p.uploaded?.includes(key) ? '已上传，可替换' : '待上传'}<br />
        <input type="file" accept=".pdf,.png,.jpg,.jpeg" onChange={e => {
          const file = e.target.files?.[0];
          if (file) upload(key, file);
          // 清空文件选择框，让用户可以再次选择同名文件进行替换。
          e.target.value = '';
        }} />
      </label>)}
    <Button type="primary" disabled={Object.keys(p.required ?? {}).some(k => !p.uploaded?.includes(k))}
      onClick={() => submit({action:'check'})}>检查材料并继续</Button>
  </>;
  // 确认报价与模拟支付是两次独立操作，各自使用不同的中断 ID 和动作。
  const pay = p.kind === 'demo_payment';
  return <>
    {p.notice && <Alert type="warning" message={p.notice} showIcon />}
    {Object.entries(p.form ?? {}).filter(([k]) => k in labels).map(([k,v]) =>
      <p key={k}>{labels[k]}　<strong>{options[k]?.[v] ?? v}</strong></p>)}
    {p.materials && <p>演示材料　{p.materials.join('、')}</p>}
    {p.quote && <Alert type="info" message={'演示保费 ¥' + p.quote.premium}
      description={<div style={{whiteSpace:'pre-line'}}>{p.quote.message}<br />
        有效至 {new Date(p.expires_at!).toLocaleString()}</div>} />}
    <Space wrap>
      {!pay && <Button onClick={() => submit({action:'edit'})}>修改信息</Button>}
      <Button type="primary" onClick={() => submit({action:pay ? 'simulate_pay' : 'approve'})}>
        {pay ? '模拟支付并生成演示保单' : p.quote ? '确认报价' : '确认提交演示案件'}
      </Button>
    </Space>
  </>;
}

// 同一页面承载申请列表和单份申请详情。每次请求完成后，以服务端返回的状态更新页面。
export function ApplicationPage({ session, onBack, onSessionExpired }: Props) {
  const [record, setRecord] = useState<Application>();
  const [items, setItems] = useState<Application[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // 从方案卡片进入时高亮对应方案项，仍需用户手动选择。
  const preferred = useRef(new URLSearchParams(location.search).get('item_id'));
  // 每类申请保留本次创建的请求 ID。请求失败后重试可复用，收到申请记录后释放。
  const starting = useRef<Partial<Record<Kind,string>>>({});
  // 同步阻止同一页面连续点击。跨页面的并发由后端申请行锁处理。
  const lock = useRef(false);
  const p = record?.interrupt;
  const base = record ? '/' + record.workflow_type + '-applications/' + record.application_id : '';

  // 普通步骤提交 JSON，上传材料直接传文件字节，与后端流式读取方式对应。
  async function api<T>(path: string, body?: object): Promise<T> {
    const file = body instanceof File;
    const response = await fetch(API_BASE + path, {
      method: body ? 'POST' : 'GET',
      headers: { 'x-user-id':String(session.user.id), 'Content-Type':file ? body.type : 'application/json' },
      body: file ? body : JSON.stringify(body),
    });
    if (response.status === 401) onSessionExpired();
    if (!response.ok) {
      const detail = (await response.json().catch(() => null))?.detail;
      throw new ApiError(typeof detail === 'string' ? detail : '请求失败，请刷新后重试', response.status);
    }
    return response.json();
  }

  // 不传路径时合并两类申请列表。传入路径时获取或推进一份申请。
  async function load(path?: string, body?: object) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      if (!path) {
        const rows = await Promise.all(['claim','insurance'].map(k => api<Application[]>('/'+k+'-applications')));
        setItems(rows.flat().sort((a,b) => Date.parse(b.updated_at)-Date.parse(a.updated_at)));
        setRecord(undefined);
        history.replaceState({}, '', '/apply');
      } else {
        const row = await api<Application>(path, body);
        delete starting.current[row.workflow_type];
        setRecord(row);
        // 地址栏只保存申请类型和 ID。刷新时重新请求详情，避免在 URL 中暴露表单内容。
        history.replaceState({}, '', '/apply?kind='+row.workflow_type+'&id='+row.application_id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : '操作失败，请重试');
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  // 新申请使用新的请求 ID，同一次创建重试沿用先前的 ID。
  function start(kind: Kind) {
    const request_id = starting.current[kind] ??= crypto.randomUUID();
    void load('/' + kind + '-applications', {request_id});
  }

  // 优先恢复已有申请，其次处理方案卡片入口，直接打开页面时显示列表。
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const kind = params.get('kind'), id = params.get('id');
    if ((kind === 'claim' || kind === 'insurance') && id) void load('/'+kind+'-applications/'+encodeURIComponent(id));
    else if (preferred.current) start('insurance');
    else void load();
  }, []);

  // 所有交互都携带当前步骤的确认 ID，后端据此识别旧页面的重复操作。
  function send(data: Values, action='resume') {
    void load(base+'/'+action, {confirmation_id:p?.confirmation_id, data});
  }

  return <div className="application-page">
    <header className="advisor-header">
      <div className="brand"><span className="brand__mark"><SafetyCertificateOutlined /></span>
        <span><strong>安心保</strong><small>投保与理赔</small></span></div>
      <Button icon={<ArrowLeftOutlined />} onClick={onBack}>返回顾问</Button>
    </header>
    <main className="application-shell">
      <section className="application-flow" style={busy ? {opacity:0.7,pointerEvents:'none'} : undefined}>
        <Alert showIcon type="warning" message="仅供演示，请勿填写真实个人信息或上传真实医疗资料。不会实际扣款、承保或报案。" />
        {error && <Alert type="error" showIcon message={error}
          action={<Button onClick={() => void load(base || undefined)}>刷新</Button>} />}
        {!record ? <>
          <Space wrap>
            <Button type="primary" loading={busy} onClick={() => start('insurance')}>投保申请</Button>
            <Button loading={busy} onClick={() => start('claim')}>理赔申请</Button>
          </Space>
          <List header={<strong>我的申请</strong>} dataSource={items} locale={{emptyText:'暂无申请'}}
            renderItem={r => <List.Item actions={[<Button key="view" onClick={() =>
              void load('/'+r.workflow_type+'-applications/'+r.application_id)}>{r.result?'查看结果':'继续办理'}</Button>]}>
              <List.Item.Meta title={titles[r.workflow_type]+' · '+titles[r.current_step || r.status]}
                description={new Date(r.updated_at).toLocaleString()+' · 尾号 '+r.application_id.slice(-6)} />
            </List.Item>} />
        </> : <>
          <Space wrap><Button onClick={() => void load()}>我的申请</Button>
            <strong>{titles[record.workflow_type]}</strong><Typography.Text type="secondary">
              申请尾号 {record.application_id.slice(-6)}</Typography.Text></Space>
          {p && <>
            <Steps size="small" current={steps[record.workflow_type].indexOf(p.kind)}
              items={steps[record.workflow_type].map(k => ({title:titles[k]}))} />
            <div className="application-step-body">
              {p.choice && <h2>{p.choice.name} {p.choice.number}</h2>}
              {p.error && <Alert type="warning" message={p.error} />}
              {/* 每次中断 ID 变化时重新挂载表单，使退回修改时显示服务端保存的新值。 */}
              <CurrentStep key={p.confirmation_id} prompt={p} preferred={preferred.current} submit={send}
                upload={(key,file) => void load(base+'/documents?'+new URLSearchParams({
                  category:key,confirmation_id:p.confirmation_id}),file)} />
            </div>
            <div className="application-actions">
              <Popconfirm title="取消后无法继续这份申请，确定取消？" onConfirm={() => send({}, 'cancel')}>
                <Button danger>取消申请</Button>
              </Popconfirm>
              <Button onClick={() => void load()}>稍后继续</Button>
            </div>
          </>}
          {record.result && <Alert type={['submitted','completed'].includes(record.status)?'success':'info'}
            showIcon message={record.result.message} description={<div style={{overflowWrap:'anywhere'}}>
              {record.result.order_number && <p>演示订单号 {record.result.order_number}</p>}
              {record.result.policy_number && <p>演示保单号 {record.result.policy_number}</p>}
              {record.result.claim_number && <p>演示案件号 {record.result.claim_number}</p>}
            </div>} />}
          {/* 节点执行异常后从检查点继续，复用原申请 ID。 */}
          {record.status === 'retryable' && <Button onClick={() => void load(base+'/retry', {})}>恢复上次进度</Button>}
        </>}
      </section>
    </main>
  </div>;
}

