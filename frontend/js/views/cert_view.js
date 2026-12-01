export const certView = `
<section class="view" v-if="tab===5">
  <header class="view-head"><h2>审定证书</h2><p class="muted">甲路径同事务直发：封存校验+互斥占位+正式证插入捆一笔；乙路径草案旁路已锁死</p></header>
  <details class="help-block">
    <summary>落库路径说明（取舍已定）</summary>
    <p>择定甲路径：封存校验、审定发证互斥占位与正式证插入捆进同一事务，不齐套整笔失败，正式证表一行都不增。</p>
    <p>乙路径（影子草案/升正）本枪锁死，端点拒写留痕；正式区只认同事务直写。</p>
    <p>封存戳与正式证号同窗对照：正式证行须见 DUS 封存戳，错位即红，禁止借角标代签收。</p>
  </details>
  <div class="panel" v-if="canDispatch">
    <div class="toolbar">
      <select v-model.number="certForm.season_id"><option v-for="s in seasons" :key="s.id" :value="s.id">{{ s.code }}</option></select>
      <select v-model.number="certForm.variety_id"><option v-for="v in varieties" :key="v.id" :value="v.id">{{ v.name }}</option></select>
      <input v-model="certForm.conclusion" placeholder="审定结论" style="min-width:180px" />
      <button class="btn accent" :disabled="!certSealOk" @click="postFormalCert">正式发证</button>
      <span class="pill" :class="certSealOk?'ok':'bad'">{{ certSealOk ? 'DUS 已封存 · 可发证' : '未封存 DUS · 禁正式发证' }}</span>
    </div>
    <p class="hint">未封存 DUS 时发证按钮锁灰；服务端同事务整笔拒写且留痕。草案旁路已锁死，不再提供。</p>
  </div>
  <table class="data-table stripe">
    <thead><tr><th>证号</th><th>季</th><th>品种</th><th>性质</th><th>DUS状态</th><th>封存戳</th><th>账实</th><th>结论</th><th>开立人</th></tr></thead>
    <tbody>
      <tr v-for="c in certificates" :key="c.id" :class="c.ledger_ok === false ? 'ledger-bad' : c.cert_kind">
        <td>{{ c.cert_no || '—' }}</td><td>{{ c.season_code }}</td><td>{{ c.variety_name }}</td>
        <td>
          <span class="pill" :class="c.cert_kind==='formal'?'ok':(c.cert_kind==='voided'?'warn':'warn')">
            {{ c.kind_label || (c.cert_kind==='formal'?'正式证':(c.cert_kind==='draft'?'影子草案':'已作废')) }}
          </span>
        </td>
        <td><span class="pill" :class="c.dus_status==='sealed'?'ok':'warn'">{{ c.dus_status_label || '无DUS' }}</span></td>
        <td class="muted">{{ c.dus_sealed_at || '—' }}</td>
        <td>
          <span class="pill" :class="c.ledger_ok === false ? 'bad' : 'ok'">
            {{ c.ledger_label || (c.ledger_ok === false ? '封存错位' : '账实相符') }}
          </span>
        </td>
        <td>{{ c.conclusion }}</td><td class="muted">{{ c.created_by }}</td>
      </tr>
    </tbody>
  </table>
</section>`;
