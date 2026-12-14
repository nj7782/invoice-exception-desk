const $ = id => document.getElementById(id);
const local = document.documentElement.dataset.mode === 'local';
const currency = new Intl.NumberFormat('en-IN', {style:'currency', currency:'INR'});
const money = n => n == null ? 'Unavailable' : currency.format(n);
const escapeHTML = value => String(value).replace(/[&<>"']/g, c => '&#'+c.charCodeAt(0)+';');
const paths = [
  'M3 4h18v16H3z M3 13h5l2 3h4l2-3h5',
  'M12 2a10 10 0 1 0 .01 0 M12 6v6l4 2',
  'M3 12l6 6L21 5',
  'M4 5h16v15H4z M8 10h8 M8 15h8 M8 2v5 M16 2v5',
  'M12 3 1 21h22z M12 9v5 M12 17v.4'
];
const icon = i => '<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[i]+'"/></svg>';
const reasons = {
  QTY_SHORT:['Quantity shortfall','3.2','The billed quantity exceeds the goods received.'],
  PRICE_VARIANCE:['Price outside tolerance','3.3–3.4','The invoiced price exceeds the allowed 2% variance.'],
  GST_MISMATCH:['GST mismatch','3.5','Check the billed tax against the item master and invoice total.'],
  MISSING_GRN:['Missing goods receipt','6.1','Hold this invoice until stores posts proof of delivery.'],
  VENDOR_BLOCKED:['Blocked vendor','5.2','The vendor is blocked. Refer this invoice to the AP manager.'],
  BANK_CHANGE_RISK:['Recent bank change','5.1','Call the vendor to verify the bank change before releasing payment.'],
  DUPLICATE:['Possible duplicate','4.1','Another invoice from this vendor matches the amount and reference or date window.'],
  UNKNOWN_PO:['Purchase order unavailable','6.2','Verify the purchase order and source records before payment.'],
  CLEAN_MATCH:['Checks passed','3.1','All required checks passed.']
};
const labels = {fraud_detector:'Fraud & vendor status',grn_quantity_checker:'Goods received',po_price_matcher:'Price & agreements',gst_validator:'GST validation'};
const storeKey = 'kestrel-demo-v1';
let rows=[], group='pending', selected, tab=0, timer;
function toast(message){
  $('notice').textContent=message;
  clearTimeout(timer);
  timer=setTimeout(()=>$('notice').textContent='',3500);
}
async function load(){
  const res=await fetch(local?'api/queue':'demo.json',{cache:'no-store'});
  if(!res.ok) throw Error('Queue unavailable');
  rows=await res.json();
  if(!local){
    const saved=JSON.parse(localStorage.getItem(storeKey)||'{}');
    for(const r of rows) if(r.status==='pending' && ['approved','rejected'].includes(saved[r.id])) r.status=saved[r.id];
  }
  render();
}
const groups = [
  ['all','All invoices',''],['pending','Needs review','hold'],
  ['reviewed','Reviewed','pay'],['automatic','Auto-cleared','']
];
function matches(r,key){
  return key==='all' || (key==='reviewed'?['approved','rejected'].includes(r.status):r.status===key);
}
function pill(status){
  return '<span class="pill '+escapeHTML(status)+'">'+escapeHTML(status==='automatic'?'Auto-cleared':status)+'</span>';
}
function render(){
  $('mode').textContent=local?'Local ERP':'Demo workspace';
  $('reset').textContent=local?'Refresh':'Reset demo';
  $('scope').textContent=local?'Local mock ERP · Approval records':'Synthetic invoices · Changes saved in this browser';
  $('metrics').innerHTML=groups.map(([key,text,color],i)=>'<button data-key="'+key+'" class="'+(key===group?'active':'')+'" aria-pressed="'+(key===group)+'"><span class="icon '+color+'">'+icon(i)+'</span><span>'+text+'<b>'+rows.filter(r=>matches(r,key)).length+'</b></span></button>').join('');
  const q=$('query').value.trim().toLowerCase();
  const visible=rows.filter(r=>matches(r,group) && (!$('filter').value || r.result.decision===$('filter').value) &&
    [r.id,r.vendor,r.po].join(' ').toLowerCase().includes(q));
  $('count').textContent=visible.length+' shown';
  if(!visible.some(r=>r.id===selected)){selected=visible[0]?.id;tab=0;}
  $('rows').innerHTML=visible.map(r=>'<button class="row '+(selected===r.id?'selected':'')+'" data-id="'+escapeHTML(r.id)+'"><strong>'+escapeHTML(r.vendor.replace(/ Pvt Ltd$/,''))+'</strong><span>'+money(r.result.amount)+'</span><small>'+escapeHTML(r.id)+'</small>'+pill(r.status==='pending'?r.result.decision:r.status)+'</button>').join('')||'<p class="empty">No matching invoices</p>';
  detail(visible.find(r=>r.id===selected));
}
function detail(r){
  if(!r){
    $('detail').innerHTML='<div class="empty"><h2>No invoice selected</h2><p>Choose another queue or clear the search.</p></div>';
    return;
  }
  const e=escapeHTML, x=r.result, pending=r.status==='pending';
  const [title,section,message]=reasons[x.reason_code];
  const issues=x.lines.flatMap(line=>line.issues);
  const refs=x.citations.map(c=>'<code>'+e(c)+'</code>').join('');
  const warning=x.other_reasons.some(v=>['agent_errors_occurred','missing_required_data'].includes(v));
  const explanation=warning?'A required check could not be verified. Review the source records.':
    issues.join(' ') || (x.decision==='pay' && x.needs_human?'Payments above ₹5,00,000 require manager approval.':message);
  const lines=r.items.map(i=>'<tr class="'+(x.lines.some(l=>l.line_id===i.line_id)?'flag':'')+'"><td>'+e(i.description)+'<small>'+e(i.item_code)+'</small></td><td>'+i.qty+'</td><td>'+money(i.unit_price)+'</td><td>'+i.gst_rate+'%</td><td>'+money(i.line_amount)+'</td></tr>').join('');
  const panels=[
    '<table><thead><tr><th>Item</th><th>Qty</th><th>Unit price</th><th>GST</th><th>Net amount</th></tr></thead><tbody>'+lines+'</tbody></table>',
    r.agents?Object.entries(labels).map(([key,name],i)=>{
      const ran=r.agents.includes(key);
      const mode=ran?((r.agent_modes&&r.agent_modes[key])||'no model calls recorded'):'Not selected';
      return '<div class="step"><code>0'+(i+1)+'</code><span>'+name+'<small>'+e(mode)+'</small></span><b>'+(ran?'Completed':'Skipped')+'</b></div>';
    }).join('')+'<p>'+e(r.run_label||('Run · '+x.case_id))+'</p>':'<p>Open the local run log for trace '+e(x.trace_id)+'.</p>',
    '<h3>AP-POL §'+section+'</h3><p>'+e(message)+'</p><br><h3>Decision record</h3><p>'+e(x.reason_code)+' · '+e(x.trace_id)+'</p><p>Manager approval '+(x.needs_human?'required':'not required')+'</p>'
  ];
  const tabs=['Line items','Agent checks','Policy & trace'];
  $('detail').innerHTML='<div class="flex"><span class="mono">'+e(r.id)+'</span>'+pill(x.decision)+'<small class="push">'+e(r.date)+'</small></div>'+
    '<div class="summary"><h2>'+e(r.vendor)+'</h2><b class="total">'+money(x.amount)+'</b></div>'+
    '<p>Purchase order '+e(r.po)+' · '+r.items.length+' item'+(r.items.length===1?'':'s')+'</p>'+
    '<div class="finding '+x.decision+'">'+icon(x.decision==='pay'?2:4)+'<div><h3>'+(warning?'Manual review required':title)+' · §'+section+'</h3><p>'+e(explanation)+'</p></div></div>'+
    '<nav>'+tabs.map((t,i)=>'<button data-tab="'+i+'" class="'+(i===tab?'active':'')+'">'+t+'</button>').join('')+'</nav>'+
    '<div class="panel">'+panels[tab]+'<div class="refs"><small>Evidence</small>'+refs+'</div></div>'+
    '<div class="flex actions">'+(pending?'<p>Manager approval required</p><button data-act="reject">Reject</button><button class="primary" data-act="approve">Approve '+e(x.decision)+'</button>':pill(r.status)+'<p>Decision recorded</p>')+'</div>';
}
$('query').oninput=$('filter').onchange=()=>{render();$('rows').scrollTop=0;};
$('metrics').onclick=ev=>{
  const btn=ev.target.closest('button');if(!btn)return;
  group=btn.dataset.key;$('query').value=$('filter').value='';render();$('rows').scrollTop=0;
};
$('rows').onclick=ev=>{
  const row=ev.target.closest('button');if(!row)return;
  selected=row.dataset.id;tab=0;render();
  if(innerWidth<=780)$('detail').scrollIntoView({behavior:'smooth'});
};
function confirmAction(question,text,callback){
  const dialog=document.querySelector('dialog');
  $('question').textContent=question;$('explain').textContent=text;
  dialog.returnValue='';dialog.onclose=async()=>{
    if(dialog.returnValue!=='yes')return;
    try{await callback();}catch{toast('Could not save. Refresh and try again.');}
  };
  dialog.showModal();
}
$('detail').onclick=ev=>{
  const {tab:index,act}=ev.target.dataset;
  if(index!==undefined){tab=Number(index);render();return;}
  if(!act)return;
  const r=rows.find(row=>row.id===selected);
  const approved=act==='approve';
  confirmAction((approved?'Approve ':'Reject ')+r.result.decision+' for '+r.id+'?',
    local?(approved?'This writes the recommendation to the mock ERP.':'This closes the request without applying it.'):'This changes only your demo queue. No payment or email will be sent.',
    async()=>{
      if(local){
        const response=await fetch('api/decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:r.id,action:act,trace:r.result.trace_id})});
        if(!response.ok)throw Error();
      }else{
        const saved=JSON.parse(localStorage.getItem(storeKey)||'{}');
        saved[r.id]=approved?'approved':'rejected';localStorage.setItem(storeKey,JSON.stringify(saved));
      }
      await load();toast(r.id+' · Recommendation '+(approved?'approved':'rejected'));
    });
};
$('reset').onclick=()=>local?load():confirmAction('Reset this demo?','Clear your decisions and restore the original queue.',()=>{
  localStorage.removeItem(storeKey);group='pending';selected=null;$('query').value=$('filter').value='';return load();
});
load().catch(()=>$('detail').textContent='Unable to open the queue. Check your connection and refresh.');
