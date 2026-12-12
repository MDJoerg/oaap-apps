"""$metadata fixtures for the tests of odata-mcp (synthetic, small)."""

V2 = b"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"
 xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" xmlns:sap="http://www.sap.com/Protocols/SAPData">
<edmx:DataServices m:DataServiceVersion="2.0">
<Schema Namespace="LOG_SRV" xmlns="http://schemas.microsoft.com/ado/2008/09/edm">
 <EntityType Name="Log"><Key><PropertyRef Name="LogHandle"/></Key>
  <Property Name="LogHandle" Type="Edm.String" Nullable="false" MaxLength="22" sap:label="Log Handle"/>
  <Property Name="Severity" Type="Edm.String" MaxLength="1" sap:label="Severity" sap:text="SeverityText"/>
  <Property Name="SeverityText" Type="Edm.String" sap:label="Severity Text" sap:filterable="false"/>
  <Property Name="CreatedAt" Type="Edm.DateTime" sap:label="Created" sap:sortable="true"/>
  <Property Name="SearchFrom" Type="Edm.DateTime" sap:label="Search From" sap:required-in-filter="true"/>
  <Property Name="Text" Type="Edm.String" sap:label="Text" sap:filterable="false"/>
  <Property Name="Amount" Type="Edm.Decimal" Precision="15" Scale="2" sap:label="Amount"/>
  <Property Name="Count" Type="Edm.Int64" sap:label="Count"/>
  <NavigationProperty Name="Messages" Relationship="LOG_SRV.LogMessages" FromRole="L" ToRole="M"/>
 </EntityType>
 <EntityType Name="Message"><Key><PropertyRef Name="LogHandle"/><PropertyRef Name="No"/></Key>
  <Property Name="LogHandle" Type="Edm.String" Nullable="false"/>
  <Property Name="No" Type="Edm.Int32" Nullable="false" sap:label="Number"/>
  <Property Name="Msg" Type="Edm.String" sap:label="Message"/>
 </EntityType>
 <EntityType Name="SeverityVH"><Key><PropertyRef Name="Code"/></Key><Property Name="Code" Type="Edm.String"/></EntityType>
 <Association Name="LogMessages"><End Type="LOG_SRV.Log" Multiplicity="1" Role="L"/><End Type="LOG_SRV.Message" Multiplicity="*" Role="M"/></Association>
 <EntityContainer Name="LOG_SRV_Entities" m:IsDefaultEntityContainer="true">
  <EntitySet Name="LogSet" EntityType="LOG_SRV.Log" sap:creatable="false" sap:updatable="false" sap:deletable="false" sap:searchable="true" sap:requires-filter="true"/>
  <EntitySet Name="MessageSet" EntityType="LOG_SRV.Message" sap:creatable="false"/>
  <EntitySet Name="SeverityVHSet" EntityType="LOG_SRV.SeverityVH"/>
  <FunctionImport Name="GetStats" ReturnType="LOG_SRV.Message" EntitySet="MessageSet" m:HttpMethod="GET" sap:label="Statistics">
   <Parameter Name="Since" Type="Edm.DateTime" Mode="In" Nullable="false"/>
  </FunctionImport>
  <FunctionImport Name="DeleteOld" ReturnType="LOG_SRV.Message" EntitySet="MessageSet" m:HttpMethod="POST"/>
 </EntityContainer>
 <Annotations Target="LOG_SRV.Log" xmlns="http://docs.oasis-open.org/odata/ns/edm">
  <Annotation Term="com.sap.vocabularies.UI.v1.LineItem"><Collection>
   <Record Type="com.sap.vocabularies.UI.v1.DataField"><PropertyValue Property="Value" Path="LogHandle"/></Record>
   <Record Type="com.sap.vocabularies.UI.v1.DataField"><PropertyValue Property="Value" Path="Severity"/></Record>
   <Record Type="com.sap.vocabularies.UI.v1.DataField"><PropertyValue Property="Value" Path="CreatedAt"/></Record>
  </Collection></Annotation>
 </Annotations>
</Schema></edmx:DataServices></edmx:Edmx>"""

# a gateway annotation model (V2 *_VAN): HeaderInfo and a LineItem the service overrides
V2_VAN = b"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="4.0" xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx">
<edmx:Reference Uri="x"><edmx:Include Namespace="com.sap.vocabularies.UI.v1" Alias="UI"/></edmx:Reference>
<edmx:DataServices><Schema Namespace="log_van" xmlns="http://docs.oasis-open.org/odata/ns/edm">
 <Annotations Target="LOG_SRV.Log">
  <Annotation Term="UI.HeaderInfo"><Record><PropertyValue Property="TypeName" String="Log"/>
   <PropertyValue Property="TypeNamePlural" String="Logs"/>
   <PropertyValue Property="Title"><Record><PropertyValue Property="Value" Path="Text"/></Record></PropertyValue></Record></Annotation>
  <Annotation Term="UI.LineItem"><Collection><Record Type="UI.DataField"><PropertyValue Property="Value" Path="Text"/></Record></Collection></Annotation>
 </Annotations>
 <Annotations Target="LOG_SRV.Message"><Annotation Term="UI.HeaderInfo"><Record><PropertyValue Property="TypeNamePlural" String="Messages"/></Record></Annotation></Annotations>
</Schema></edmx:DataServices></edmx:Edmx>"""

V4 = b"""<?xml version="1.0" encoding="utf-8"?>
<edmx:Edmx Version="4.0" xmlns:edmx="http://docs.oasis-open.org/odata/ns/edmx" xmlns="http://docs.oasis-open.org/odata/ns/edm">
<edmx:Reference Uri="a"><edmx:Include Namespace="com.sap.vocabularies.Common.v1" Alias="SAP__common"/></edmx:Reference>
<edmx:Reference Uri="b"><edmx:Include Namespace="Org.OData.Capabilities.V1" Alias="SAP__capabilities"/></edmx:Reference>
<edmx:Reference Uri="c"><edmx:Include Namespace="com.sap.vocabularies.UI.v1" Alias="SAP__UI"/></edmx:Reference>
<edmx:Reference Uri="d"><edmx:Include Namespace="Org.OData.Core.V1" Alias="SAP__core"/></edmx:Reference>
<edmx:DataServices><Schema Namespace="com.sap.gateway.srvd.zui_inc.v0001" Alias="SAP__self">
 <EntityType Name="IncidentType"><Key><PropertyRef Name="IncidentUUID"/></Key>
  <Property Name="IncidentUUID" Type="Edm.Guid" Nullable="false"/>
  <Property Name="IncidentNumber" Type="Edm.String" MaxLength="10"/>
  <Property Name="Status" Type="Edm.String" MaxLength="1"/>
  <Property Name="Title" Type="Edm.String" MaxLength="200"/>
  <Property Name="Details" Type="Edm.String"/>
  <Property Name="Cost" Type="Edm.Decimal" Precision="15" Scale="2"/>
  <Property Name="LastSeen" Type="Edm.DateTimeOffset" Precision="7"/>
  <Property Name="Day" Type="Edm.Date"/>
  <NavigationProperty Name="_Occurrence" Type="Collection(com.sap.gateway.srvd.zui_inc.v0001.OccurrenceType)"/>
 </EntityType>
 <EntityType Name="OccurrenceType"><Key><PropertyRef Name="OccurrenceUUID"/></Key>
  <Property Name="OccurrenceUUID" Type="Edm.Guid" Nullable="false"/><Property Name="At" Type="Edm.DateTimeOffset"/>
 </EntityType>
 <EntityType Name="ProjectType"><Key><PropertyRef Name="ProjectUuid"/><PropertyRef Name="IsActiveEntity"/></Key>
  <Property Name="ProjectUuid" Type="Edm.Guid" Nullable="false"/><Property Name="IsActiveEntity" Type="Edm.Boolean" Nullable="false"/>
  <Property Name="HasDraftEntity" Type="Edm.Boolean"/><Property Name="Name" Type="Edm.String"/>
 </EntityType>
 <ComplexType Name="Pseudonym"><Property Name="Value" Type="Edm.String"/></ComplexType>
 <Function Name="getMine" IsBound="true"><Parameter Name="_it" Type="Collection(com.sap.gateway.srvd.zui_inc.v0001.IncidentType)" Nullable="false"/>
  <ReturnType Type="com.sap.gateway.srvd.zui_inc.v0001.Pseudonym" Nullable="false"/></Function>
 <Action Name="setPriority" IsBound="true"><Parameter Name="_it" Type="com.sap.gateway.srvd.zui_inc.v0001.IncidentType" Nullable="false"/>
  <Parameter Name="Priority" Type="Edm.String" Nullable="false"/><ReturnType Type="com.sap.gateway.srvd.zui_inc.v0001.IncidentType"/></Action>
 <EntityContainer Name="Container">
  <EntitySet Name="Incident" EntityType="com.sap.gateway.srvd.zui_inc.v0001.IncidentType"><NavigationPropertyBinding Path="_Occurrence" Target="Occurrence"/></EntitySet>
  <EntitySet Name="Occurrence" EntityType="com.sap.gateway.srvd.zui_inc.v0001.OccurrenceType"/>
  <EntitySet Name="Project" EntityType="com.sap.gateway.srvd.zui_inc.v0001.ProjectType"/>
 </EntityContainer>
 <Annotations Target="SAP__self.IncidentType"><Annotation Term="SAP__UI.LineItem"><Collection>
   <Record Type="SAP__UI.DataField"><PropertyValue Property="Value" Path="IncidentNumber"/></Record>
   <Record Type="SAP__UI.DataField"><PropertyValue Property="Value" Path="Title"/></Record>
   <Record Type="SAP__UI.DataFieldForAction"><PropertyValue Property="Action" String="x"/></Record></Collection></Annotation>
  <Annotation Term="SAP__UI.HeaderInfo"><Record><PropertyValue Property="TypeName" String="Incident"/>
   <PropertyValue Property="TypeNamePlural" String="Incidents"/>
   <PropertyValue Property="Title"><Record><PropertyValue Property="Value" Path="Title"/></Record></PropertyValue></Record></Annotation></Annotations>
 <Annotations Target="SAP__self.IncidentType/Status"><Annotation Term="SAP__common.Label" String="Status"/>
  <Annotation Term="SAP__common.Text" Path="StatusText"/><Annotation Term="SAP__core.Computed"/></Annotations>
 <Annotations Target="SAP__self.IncidentType/Details"><Annotation Term="SAP__common.Label" String="Details"/></Annotations>
 <Annotations Target="SAP__self.Container/Incident">
  <Annotation Term="SAP__capabilities.SearchRestrictions"><Record><PropertyValue Property="Searchable" Bool="true"/></Record></Annotation>
  <Annotation Term="SAP__capabilities.FilterRestrictions"><Record><PropertyValue Property="NonFilterableProperties"><Collection>
   <PropertyPath>Details</PropertyPath></Collection></PropertyValue></Record></Annotation>
  <Annotation Term="SAP__capabilities.InsertRestrictions"><Record><PropertyValue Property="Insertable" Bool="false"/></Record></Annotation></Annotations>
 <Annotations Target="SAP__self.Container/Project"><Annotation Term="SAP__common.DraftRoot"><Record/></Annotation></Annotations>
 <Annotations Target="SAP__self.setPriority(SAP__self.IncidentType)"><Annotation Term="SAP__core.OperationAvailable" Path="_it/x"/></Annotations>
</Schema></edmx:DataServices></edmx:Edmx>"""
